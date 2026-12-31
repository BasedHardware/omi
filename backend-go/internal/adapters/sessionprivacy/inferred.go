package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

const waitRangeSQL = `UPDATE session_privacy_purges p SET capture_start_s=s.capture_start_s,capture_end_s=s.capture_end_s
		FROM sessions s WHERE p.uid=$1 AND p.conversation_id=$2 AND p.capture_start_s IS NULL AND s.uid=p.uid AND s.conversation_id=$2`

// Only a confirmed deletion permits storage deletes. Without proof, the bucket
// expires staged objects. The last copy of a transcript must survive.
// A wait leaves the transaction usable, as in runPurge.
func (s Store) verify(ctx context.Context, tx pgx.Tx, e *slice, uid, conversation string, checkStorage bool) (wait, err error) {
	if e.Verify == nil {
		return nil, errors.New("missing conversation authority")
	}
	verdict, err := e.Verify(ctx, uid, conversation)
	if err != nil {
		return nil, err
	}
	switch verdict {
	case VerdictDeleted:
		return nil, nil
	case VerdictMissing:
		// Seven days is the shortest bucket rule. Longer rules, replacement
		// copies and delayed lifecycle runs are respected by checking every prefix.
		if _, err = tx.Exec(ctx, waitRangeSQL, uid, conversation); err != nil || !checkStorage {
			return errMissing, err
		}
		e.expiryOnly = true
		e.Remove = e.requireExpired
		return nil, nil
	case VerdictOwnerDeleting:
		// Until it is fenced, a purge blocks every capture without a target. This one can wait
		// for days, so give it the recording's own range.
		_, err = tx.Exec(ctx, waitRangeSQL, uid, conversation)
		return errOwnerDeleting, err
	case VerdictLive:
		// Dropping the row would leave the session marked deleted with nothing to find it by.
		_, err = tx.Exec(ctx, waitRangeSQL, uid, conversation)
		return errRestore, err
	case VerdictUnknown:
	}
	return nil, errors.New("unknown conversation state")
}

// Only the already retired, bound session proves which chunks belonged to the
// missing card. Do not touch provisional sessions or an outstanding lease.
const expiredChunksSQL = `SELECT c.chunk_key FROM sessions s JOIN session_chunks c USING(uid,session_id)
 WHERE s.uid=$1 AND s.conversation_id=$2 AND s.deleted_at IS NOT NULL
 AND (c.lease_until IS NULL OR c.lease_until<=statement_timestamp())
 AND (c.result IS NULL OR c.object_uri IS NOT NULL) ORDER BY c.chunk_key LIMIT $3`

func (w *slice) requireExpired(ctx context.Context, uid, key string) error {
	if w.Expired == nil || key == "" {
		return errors.New("missing staging expiry check")
	}
	expired, err := w.Expired(ctx, uid, key)
	if err != nil {
		return err
	}
	if !expired {
		return errMissing
	}
	return nil
}

// Hold the row lock until the deletion commits. A result must not land between
// a wordless verdict and removal. A non-null result can be the last copy of the words.
func expireAudioLink(ctx context.Context, tx pgx.Tx, uid, key string) (bool, error) {
	var keep bool
	err := tx.QueryRow(ctx, `UPDATE session_chunks SET object_uri=NULL,object_generation=NULL
   WHERE uid=$1 AND chunk_key=$2 RETURNING result IS NOT NULL`, uid, key).Scan(&keep)
	return keep, err
}
