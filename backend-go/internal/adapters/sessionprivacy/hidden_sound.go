package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// whereHidden runs a statement on the tables of hidden words. Before Release has created them there is nothing to do.
func whereHidden(ctx context.Context, db interface {
	QueryRow(context.Context, string, ...any) pgx.Row
	Exec(context.Context, string, ...any) (pgconn.CommandTag, error)
}, sql string, args ...any) error {
	there, err := pg.HiddenSpeech(ctx, db)
	if err != nil || !there {
		return err
	}
	_, err = db.Exec(ctx, sql, args...)
	return err
}

// refusedSound is the sound of words that a deletion hid (sessionstore's hidden_speech), kept for an owner who now has
// E2EE or cloud sync off.
const refusedSound = `p.purge_staging AND h.object_uri IS NOT NULL`

// scheduleHiddenSound makes that sound due at once.
func scheduleHiddenSound(ctx context.Context, tx pgx.Tx, notice Notice) error {
	if !notice.PurgeStaging {
		return nil
	}
	return whereHidden(ctx, tx, "UPDATE hidden_speech SET sound_due_at=statement_timestamp() WHERE uid=$1 AND object_uri IS NOT NULL", notice.UID)
}

// purgeHiddenSound removes that sound, as purgeRefusedStaging does for a chunk. It removes only the sound.
func (s Store) purgeHiddenSound(ctx context.Context, e Eraser) (bool, error) {
	if there, err := pg.HiddenSpeech(ctx, s.pool); err != nil || !there {
		return false, err
	}
	var uid, key string
	var found bool
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, `SELECT h.uid,h.chunk_key FROM hidden_speech h JOIN session_owner_privacy p USING (uid)
			WHERE h.sound_due_at<=statement_timestamp() AND `+refusedSound+`
			ORDER BY h.sound_due_at LIMIT 1 FOR UPDATE OF h SKIP LOCKED`).Scan(&uid, &key)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		locked, err := tryOwner(ctx, tx, uid)
		if err != nil {
			return err
		}
		if !locked {
			_, err = tx.Exec(ctx, "UPDATE hidden_speech SET sound_due_at=clock_timestamp()+interval '30 seconds' WHERE uid=$1 AND chunk_key=$2", uid, key)
			return err
		}
		if err = work.permit(ctx, uid); err != nil {
			return err
		}
		if err = work.remove(ctx, uid, key); err != nil {
			return err
		}
		_, err = tx.Exec(ctx, `UPDATE hidden_speech SET object_uri=NULL,object_generation=NULL,sound_due_at=NULL,sound_wait_reason=NULL
			WHERE uid=$1 AND chunk_key=$2`, uid, key)
		return err
	})
	work.end(ctx, err)
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, `UPDATE hidden_speech SET sound_wait_reason=$1,sound_due_at=`+backoffSQL("hidden_at")+`
		WHERE uid=$2 AND chunk_key=$3 AND object_uri IS NOT NULL`, uid, key)
}
