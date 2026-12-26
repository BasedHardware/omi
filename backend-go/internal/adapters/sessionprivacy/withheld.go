package sessionprivacy

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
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
// rebuild, and a deletion grace keeps its results for a restore.
const withholdSQL = `WITH old AS (
		SELECT c.uid,c.chunk_key,c.result FROM session_chunks c
		LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		WHERE c.uid=$1 AND c.result IS NOT NULL
		  AND (c.state='failed' OR ($2 AND c.state='complete' AND c.result_revision>s.flushed))
		FOR UPDATE OF c
	), withheld AS (` + saveWithheldSQL + `)
	UPDATE session_chunks c SET result=NULL FROM old WHERE c.uid=old.uid AND c.chunk_key=old.chunk_key`

// A crashed claim becomes due again after the usual busy-owner delay.
// xmin identifies the claimed row version even if more text is appended
// without advancing the owner's notice generation or the retry timestamp.
const claimTextSQL = `UPDATE session_owner_privacy
 SET withheld_retry_at=clock_timestamp()+interval '30 seconds'
 WHERE uid=(SELECT uid FROM session_owner_privacy
  WHERE withheld_text IS NOT NULL AND withheld_retry_at<=statement_timestamp()
  ORDER BY withheld_retry_at LIMIT 1 FOR UPDATE SKIP LOCKED)
 RETURNING uid,withheld_retry_at,xmin::text`

const textLease = ` AND withheld_retry_at=$3 AND xmin::text=$4 AND withheld_retry_at>clock_timestamp()`

func waitTextSQL() string {
	return `UPDATE session_owner_privacy SET withheld_wait_reason=$1,withheld_retry_at=` + backoffSQL("withheld_since") + `
  WHERE uid=$2` + textLease
}

const clearTextSQL = `UPDATE session_owner_privacy
 SET withheld_text=NULL,withheld_since=NULL,withheld_retry_at=NULL,withheld_wait_reason=NULL
 WHERE uid=$1 AND withheld_retry_at=$2 AND xmin::text=$3 AND withheld_retry_at>clock_timestamp()
 AND pg_try_advisory_xact_lock(` + ownerLockKey + `)`

func (s Store) purgeWithheldText(ctx context.Context, e Eraser) (bool, error) {
	var uid, version string
	var until time.Time
	ctx, work := e.slice(ctx)
	err := s.pool.QueryRow(ctx, claimTextSQL).Scan(&uid, &until, &version)
	if err != nil {
		work.end(ctx, err)
		if errors.Is(err, pgx.ErrNoRows) {
			return false, nil
		}
		return false, err
	}
	if err = work.permit(ctx, uid); err == nil {
		_, err = s.pool.Exec(ctx, clearTextSQL, uid, until, version)
	}
	work.end(ctx, err)
	if err == nil {
		return true, nil
	}
	return s.settle(ctx, err, waitTextSQL(), uid, until, version)
}
