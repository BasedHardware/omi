package sessionprivacy

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// EnqueueV3Source is only for a closed recording whose last claim was
// released. Never split an unfinished upload or infer ownership by time.
func (s Store) EnqueueV3Source(ctx context.Context, uid, conversation string, created time.Time) error {
	if created.IsZero() || !ValidID(uid) || !ValidID(conversation) {
		return errors.New("invalid source purge identity")
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid); err != nil {
			return err
		}
		var partial bool
		if err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_external_receipts WHERE uid=$1 AND NOT committed)`, uid).Scan(&partial); err != nil {
			return err
		}
		if partial {
			return errors.New("source cleanup waiting for multipart settlement")
		}
		// A new notice may supersede the late initialization for that
		// same new deletion, never an older or already fenced job.
		inserted, err := tx.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id,v3_source) VALUES ($1,$2,true)
            ON CONFLICT (uid,conversation_id) DO UPDATE SET inferred=false,v3_source=true,retry_at=clock_timestamp(),wait_reason=NULL
            WHERE session_privacy_purges.finished_at IS NULL AND session_privacy_purges.v3_source IS NOT TRUE
              AND session_privacy_purges.fenced_at IS NULL AND session_privacy_purges.wait_reason IS NULL
              AND session_privacy_purges.enqueued_at > $3`, uid, conversation, created)
		if err != nil {
			return err
		}
		if inserted.RowsAffected() == 0 {
			return checkSourceRedelivery(ctx, tx, uid, conversation)
		}
		var prior bool
		if err := tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM sessions WHERE `+matchesPurge+` AND deleted_at<=$3)`, uid, conversation, created).Scan(&prior); err != nil {
			return err
		}
		if prior {
			return errors.New("source previously deleted")
		}
		// Cancel replay only for fully scoped originals. A mixed receipt
		// rolls back the entire operation and keeps the notice due.
		if err := pg.QuarantineSourceOriginals(ctx, tx, uid, conversation, sourceKeysSQL); err != nil {
			return err
		}
		// Commit a scoped fence before another upload can observe the
		// notice. With no session this blocks only explicit reuse of the ID.
		return fencePurge(ctx, tx, uid, conversation)
	})
}

func awaitSource(ctx context.Context, tx pgx.Tx, e Eraser, uid, conversation string, enqueued time.Time) (bool, error) {
	pending, err := e.AwaitSource(ctx, uid, conversation, enqueued)
	if err != nil || !pending {
		return false, err
	}
	// A successful marker read retires an earlier failed read. Never
	// clear hold, storage, owner or restore waits on this path.
	_, err = tx.Exec(ctx, `UPDATE session_privacy_purges SET retry_at=clock_timestamp()+interval '30 seconds',
        wait_reason=NULLIF(wait_reason, 'unknown'),
        capture_start_s=(SELECT min(capture_start_s) FROM sessions WHERE `+matchesPurge+`),
        capture_end_s=(SELECT max(capture_end_s) FROM sessions WHERE `+matchesPurge+`)
        WHERE uid=$1 AND conversation_id=$2`, uid, conversation)
	return true, err
}

func deferLeasedPage(ctx context.Context, tx pgx.Tx, uid, conversation string, keys []string) (bool, error) {
	// An authorized compute heartbeat can extend a lease after fencing.
	// Lock this page until deletion commits so a new heartbeat either
	// wins first (we defer) or sees that the row is gone.
	deferred, err := tx.Exec(ctx, `WITH locked AS (
            SELECT lease_until FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($3::text[]) ORDER BY chunk_key FOR UPDATE
        ), active AS (SELECT max(lease_until) AS until_at FROM locked)
        UPDATE session_privacy_purges SET retry_at=active.until_at FROM active
        WHERE uid=$1 AND conversation_id=$2 AND active.until_at>clock_timestamp()`, uid, conversation, keys)
	return deferred.RowsAffected() > 0, err
}

func checkSourceRedelivery(ctx context.Context, tx pgx.Tx, uid, conversation string) error {
	var duplicate bool
	if err := tx.QueryRow(ctx, `SELECT v3_source IS TRUE FROM session_privacy_purges WHERE uid=$1 AND conversation_id=$2`, uid, conversation).Scan(&duplicate); err != nil {
		return err
	}
	if !duplicate {
		return errors.New("unrelated existing deletion")
	}
	return nil
}
