package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// saveWithheldSQL keeps the text of the chunks in old with the owner's own row, for the cleanup.
const saveWithheldSQL = `UPDATE session_owner_privacy SET
		withheld_text=COALESCE(withheld_text,'[]'::jsonb)||(SELECT jsonb_agg(jsonb_build_object('chunk_key',old.chunk_key,'result',old.result))
			FROM old WHERE old.result IS NOT NULL),
		withheld_since=COALESCE(withheld_since,clock_timestamp()),withheld_retry_at=COALESCE(withheld_retry_at,clock_timestamp())
		WHERE uid=$1 AND EXISTS (SELECT FROM old WHERE old.result IS NOT NULL)`

// withholdSQL moves text that can no longer be published out of the chunk, in one statement so that
// none is lost. That is any text on a failed chunk, and on a protection refusal ($2) also text the
// session has not flushed. E2EE forbids publishing it. Settlement stamps the result with
// the session revision, even for the first chunk written before dirty_since. Flushed results stay for
// rebuild, and a deletion grace keeps its results for a restore. Words that an operator just brought back stay until
// they are published.
const withholdSQL = `WITH old AS (
		SELECT c.uid,c.chunk_key,c.result FROM session_chunks c
		LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		WHERE c.uid=$1 AND c.result IS NOT NULL
		  AND (c.state='failed' OR ($2 AND c.state='complete' AND c.result_revision>s.flushed AND NOT COALESCE(c.metadata ? 'returned',false)))
		FOR UPDATE OF c
	), withheld AS (` + saveWithheldSQL + `)
	UPDATE session_chunks c SET result=NULL FROM old WHERE c.uid=old.uid AND c.chunk_key=old.chunk_key`

func waitTextSQL() string {
	return `UPDATE session_owner_privacy SET withheld_wait_reason=$1,withheld_retry_at=` + backoffSQL("withheld_since") + `
		WHERE uid=$2 AND withheld_text IS NOT NULL`
}

// purgeWithheldText erases one owner's withheld text. One owner's wait never holds up another's.
func (s Store) purgeWithheldText(ctx context.Context, e Eraser) (bool, error) {
	var uid string
	var found bool
	ctx, work := e.slice(ctx)
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, `SELECT uid FROM session_owner_privacy
			WHERE withheld_text IS NOT NULL AND withheld_retry_at<=statement_timestamp()
			ORDER BY withheld_retry_at LIMIT 1 FOR UPDATE SKIP LOCKED`).Scan(&uid)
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
			_, err = tx.Exec(ctx, `UPDATE session_owner_privacy SET withheld_retry_at=clock_timestamp()+interval '30 seconds' WHERE uid=$1`, uid)
			return err
		}
		if err = work.permit(ctx, uid); err != nil {
			return err
		}
		_, err = tx.Exec(ctx, `UPDATE session_owner_privacy SET withheld_text=NULL,withheld_since=NULL,withheld_retry_at=NULL,withheld_wait_reason=NULL
			WHERE uid=$1`, uid)
		return err
	})
	work.end(ctx, err)
	if err == nil || !found {
		return found, err
	}
	return s.settle(ctx, err, waitTextSQL(), uid)
}
