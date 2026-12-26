package sessionprivacy

import (
	"context"
	"errors"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

var errNoHiddenSpeech = errors.New("the tables of hidden words are not there yet")

// MaxHiddenDeletions is how many conversations one request can name.
const MaxHiddenDeletions = 50

// DeleteHidden has the words erased that a deletion hid from these conversations, and those that are hidden from them
// later. The owner's own delete request is the only caller (backend/database/hidden_speech_deletions.py). A purge, a
// merge or a conversation that is gone never comes here. From this commit on nothing can bring the words back.
// purgeHiddenWords erases them. Without the tables DeleteHidden fails, and the caller asks again.
func (s Store) DeleteHidden(ctx context.Context, uid string, conversations []string) error {
	if !ValidID(uid) || len(conversations) == 0 || len(conversations) > MaxHiddenDeletions ||
		slices.ContainsFunc(conversations, func(id string) bool { return !ValidID(id) }) {
		return errors.New("invalid hidden words deletion")
	}
	there, err := pg.HiddenSpeech(ctx, s.pool)
	if err != nil {
		return err
	}
	if !there {
		return errNoHiddenSpeech
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// A publication that is hiding words shares this lock. Its rows are seen here, or it sees the deletion.
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+ownerLockKey+")", uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO hidden_speech_deletions(uid,conversation_id)
			SELECT t.uid,c.id FROM queue_tenants t,unnest($2::text[]) c(id) WHERE t.uid=$1
			ON CONFLICT DO NOTHING`, uid, conversations); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `UPDATE hidden_speech SET erase_asked_at=clock_timestamp(),erase_due_at=clock_timestamp()
			WHERE uid=$1 AND conversations&&$2::text[] AND erase_asked_at IS NULL`, uid, conversations)
		return err
	})
}

// purgeHiddenWords erases one chunk of the words that DeleteHidden named, with its sound.
func (s Store) purgeHiddenWords(ctx context.Context, e Eraser) (bool, error) {
	if there, err := pg.HiddenSpeech(ctx, s.pool); err != nil || !there {
		return false, err
	}
	var uid, key string
	var found bool
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, `SELECT uid,chunk_key FROM hidden_speech WHERE erase_due_at<=statement_timestamp()
			ORDER BY erase_due_at LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&uid, &key)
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
			_, err = tx.Exec(ctx, "UPDATE hidden_speech SET erase_due_at=clock_timestamp()+interval '30 seconds' WHERE uid=$1 AND chunk_key=$2", uid, key)
			return err
		}
		if err = work.permit(ctx, uid); err != nil {
			return err
		}
		if err = work.remove(ctx, uid, key); err != nil {
			return err
		}
		_, err = tx.Exec(ctx, "DELETE FROM hidden_speech WHERE uid=$1 AND chunk_key=$2", uid, key)
		return err
	})
	work.end(ctx, err)
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, `UPDATE hidden_speech SET erase_wait_reason=$1,erase_due_at=`+backoffSQL("erase_asked_at")+`
		WHERE uid=$2 AND chunk_key=$3 AND erase_asked_at IS NOT NULL`, uid, key)
}
