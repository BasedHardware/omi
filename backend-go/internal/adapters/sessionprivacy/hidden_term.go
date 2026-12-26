package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// termOver is a row of hidden_speech whose words can no longer be asked for. It is an hour late: a command that opened
// the deletions in time must still find them. Words that their owner deleted are erased by purgeHiddenWords.
const termOver = `erase_asked_at IS NULL AND hidden_until<=statement_timestamp()-interval '1 hour'`

const listOverSQL = `SELECT uid,chunk_key,capture_start_s,capture_end_s,hidden_by FROM hidden_speech
	WHERE ` + termOver + ` ORDER BY hidden_until LIMIT 200`

// waitHiddenSQL asks again a day later, or an hour later after a failure, and keeps the reason for Backlog. The sound is renewed meanwhile
// (sessionstore.KeepHiddenSound), also when a worker without this step had stopped at the end of the term. A term that
// began again since the words were found is left alone.
const waitHiddenSQL = `UPDATE hidden_speech SET erase_wait_reason=$1,
		hidden_until=statement_timestamp()+CASE WHEN $1 IN ('pending','storage_error','unknown') THEN interval '0' ELSE interval '1 day' END,
		sound_due_at=COALESCE(sound_due_at,CASE WHEN object_uri IS NOT NULL THEN statement_timestamp() END)
	WHERE uid=$2 AND chunk_key=$3 AND ` + termOver

// HiddenWords are the words of one row whose term is over, and the deletions that hid them.
type HiddenWords struct {
	UID, Key    string
	First, Last float64
	Deletions   []string
}

// EndHidden erases words that a deletion hid, and the copy of their sound, once their term is over. No setting of the
// account ends it early. Nothing goes under a legal hold, for an owner whom no timer erases or who is being deleted,
// while words that an operator has opened cannot be shown, or while any of that is unknown. It returns how many rows it
// erased.
func (s Store) EndHidden(ctx context.Context, e Eraser) (ended int, failures error) {
	if there, tableErr := pg.HiddenSpeech(ctx, s.pool); tableErr != nil || !there {
		return 0, tableErr
	}
	rows, err := s.pool.Query(ctx, listOverSQL)
	if err != nil {
		return 0, err
	}
	over, err := pgx.CollectRows(rows, pgx.RowToStructByPos[HiddenWords])
	if err != nil {
		return 0, err
	}
	for _, words := range over {
		if ctx.Err() != nil {
			return ended, errors.Join(failures, ctx.Err())
		}
		done, endErr := s.endHidden(ctx, e, words)
		failures = errors.Join(failures, endErr)
		if done {
			ended++
		}
	}
	return ended, failures
}

func (s Store) endHidden(ctx context.Context, e Eraser, words HiddenWords) (bool, error) {
	stays := e.stays(ctx, words)
	if stays == nil {
		return s.eraseOver(ctx, e, words)
	}
	_, err := s.settle(ctx, stays, waitHiddenSQL, words.UID, words.Key)
	if errors.Is(stays, errRestore) && err == nil {
		err = e.Show(ctx, words) // Only now: words whose term is over are not shown.
	}
	return false, err
}

// stays is why the end of a term must not erase these words now, or nil.
func (e Eraser) stays(ctx context.Context, words HiddenWords) error {
	opened, err := e.Opened(ctx, words)
	if err != nil {
		return err
	}
	if opened {
		return errRestore
	}
	kept, err := e.Keep(ctx, words.UID)
	if err == nil && kept {
		return errHeld
	}
	return err
}

func (s Store) eraseOver(ctx context.Context, e Eraser, words HiddenWords) (done bool, err error) {
	slice, work := e.slice(ctx)
	err = pg.InTx(slice, s.pool, func(tx pgx.Tx) error {
		var due bool
		dueErr := tx.QueryRow(slice, "SELECT true FROM hidden_speech WHERE uid=$1 AND chunk_key=$2 AND "+termOver+" FOR UPDATE SKIP LOCKED",
			words.UID, words.Key).Scan(&due)
		if errors.Is(dueErr, pgx.ErrNoRows) {
			return nil // Shown, deleted or put off since, or in use: the next look decides.
		}
		if dueErr != nil {
			return dueErr
		}
		locked, lockErr := tryOwner(slice, tx, words.UID)
		if lockErr != nil || !locked {
			return lockErr
		}
		if permitErr := work.permit(slice, words.UID); permitErr != nil {
			return permitErr
		}
		if stays := work.stays(slice, words); stays != nil {
			return stays // It began since the first look.
		}
		if removeErr := work.remove(slice, words.UID, words.Key); removeErr != nil {
			return removeErr
		}
		_, deleteErr := tx.Exec(slice, "DELETE FROM hidden_speech WHERE uid=$1 AND chunk_key=$2", words.UID, words.Key)
		done = deleteErr == nil
		return deleteErr
	})
	work.end(slice, err)
	if err == nil {
		return done, nil
	}
	_, err = s.settle(ctx, err, waitHiddenSQL, words.UID, words.Key)
	return false, err
}
