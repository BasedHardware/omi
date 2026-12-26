package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Writers lock sessions before chunks: see README, "Lock order".

// lockSessionsOf locks the sessions of chunks that the transaction will lock and then reopen.
func lockSessionsOf(ctx context.Context, tx pgx.Tx, uid string, keys []session.IdempotencyKey) error {
	_, err := tx.Exec(ctx, `SELECT FROM sessions WHERE uid=$1 AND session_id IN (
 SELECT session_id FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($2)) ORDER BY session_id FOR NO KEY UPDATE`, uid, keys)
	return err
}

// lockSettlingSQL takes the session of a chunk whose words are about to advance it.
// A deleted session is not advanced, and its cleanup removes chunks first.
const lockSettlingSQL = `SELECT FROM sessions s JOIN session_chunks c USING(uid,session_id)
	WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved' AND s.deleted_at IS NULL
	FOR NO KEY UPDATE OF s`

func lockSettling(ctx context.Context, tx pgx.Tx, uid string, key session.IdempotencyKey, token string, result session.Result) error {
	if result.Payload == nil || result.Failed {
		return nil
	}
	_, err := tx.Exec(ctx, lockSettlingSQL, uid, key, token)
	return err
}
