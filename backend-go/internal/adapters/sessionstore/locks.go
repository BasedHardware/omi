package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Writers lock sessions before chunks: see README, "Lock order".

// lockSessionsOf locks the sessions of chunks that the transaction will lock and then reopen.
func lockSessionsOf(ctx context.Context, tx pgx.Tx, uid string, keys []session.IdempotencyKey) error {
	rows, err := tx.Query(ctx, `SELECT DISTINCT session_id FROM session_chunks
		WHERE uid=$1 AND chunk_key=ANY($2) AND session_id IS NOT NULL`, uid, keys)
	if err != nil {
		return err
	}
	ids, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return err
	}
	return pg.LockSessions(ctx, tx, uid, session.LockOrder(ids))
}

// lockChunks locks chunks that the transaction will change in more than one step.
func lockChunks(ctx context.Context, tx pgx.Tx, uid string, keys []session.IdempotencyKey) error {
	if len(keys) == 0 {
		return nil
	}
	_, err := tx.Exec(ctx, `SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($2)
		ORDER BY chunk_key FOR NO KEY UPDATE`, uid, keys)
	return err
}

// lockHeldSQL takes everything a release of held audio may change. The release itself goes by
// capture time, while a deletion goes by key.
const lockHeldSQL = `SELECT FROM session_chunks c JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND c.state='pending' AND (` + parkedChunk + ` OR ` + heldChunk + `) ORDER BY c.chunk_key FOR NO KEY UPDATE OF c`

func lockHeld(ctx context.Context, tx pgx.Tx, uid string) error {
	_, err := tx.Exec(ctx, lockHeldSQL, uid)
	return err
}

// lockSettlingSQL takes the session of a chunk whose result is about to advance it: words, or the silence of a recording.
// A deleted session is not advanced. A settle that waited while it was deleted keeps the lock, so the cleanup locks it first too.
const lockSettlingSQL = `SELECT FROM sessions s JOIN session_chunks c USING(uid,session_id)
	WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved' AND s.deleted_at IS NULL
	  AND (c.kind='native_record' OR $4)
	FOR NO KEY UPDATE OF s`

func lockSettling(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, token string, result session.Result) error {
	if result.Failed {
		return nil
	}
	_, err := tx.Exec(ctx, lockSettlingSQL, uid, key, token, result.Payload != nil)
	return err
}

// leaveToCleanup fails while a cleanup holds the owner. The cleanup removes chunk after chunk and gives back what each
// one reserved, so a writer that corrects the month at the same time can close a circle with it. It fails instead of
// waiting: the caller's scope holds the erasure barrier on another connection.
func leaveToCleanup(ctx context.Context, tx pgx.Tx, uid string) error {
	var free bool
	err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid).Scan(&free)
	if err == nil && !free {
		return queue.ErrState
	}
	return err
}
