package sessionstore

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// CancelOutcome says what an owner's request to delete an upload came to.
type CancelOutcome string

const (
	// CancelStopped means nothing of the upload is or will be published.
	CancelStopped CancelOutcome = "cancelled"
	// CancelPublished means that a conversation already has text of the upload. Whatever was
	// not published yet is stopped.
	CancelPublished CancelOutcome = "already_processed"
	// CancelAbsent means the owner has no such upload.
	CancelAbsent CancelOutcome = "not_found"
	// CancelBusy means another worker holds part of the upload. Nothing changed.
	CancelBusy CancelOutcome = "in_progress"
	// CancelRefused is audio that another server record also keeps, so stopping it here would
	// not stop it. Nothing changed.
	CancelRefused CancelOutcome = "not_cancellable"
)

// Cancellation is the state of an upload after its owner asked to delete it.
type Cancellation struct {
	Outcome CancelOutcome
	// Erased is false while a staged copy waits for the cleanup.
	Erased bool
	// Conversations have published text of the upload.
	Conversations []string
}

const (
	// cancelLockWait must leave the route time to answer after waiting for a publication.
	cancelLockWait = "4s"
	cancelTries    = 3
)

// ownerStopped is a chunk whose owner deleted its upload before the text was published. The key
// lists the deleted uploads. A new upload of the same audio, by a recording that shared a
// deleted upload, may reopen it, which moves the list to owner_cancelled_before.
const ownerStopped = `COALESCE(c.metadata ? 'owner_cancelled',false)`

// stoppedBy is true for a chunk that this deleted upload ($2) stopped, even if reopened since.
const stoppedBy = `COALESCE(c.metadata->'owner_cancelled' ? $2 OR c.metadata->'owner_cancelled_before' ? $2,false)`

// reopenableStop is a stopped chunk that another upload may start again.
const reopenableStop = `(c.state='failed' AND ` + ownerStopped + `)`

// As in statusSQL, look the handle up before filtering by owner.
const cancelPartsSQL = `WITH c AS MATERIALIZED (SELECT uid,session_id,chunk_key,kind,state,result,result_revision,metadata,
			staging_purge_at,object_uri FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT c.chunk_key,COALESCE(c.session_id,''),
		c.kind<>'external_upload' OR s.journal_generation IS NOT NULL OR COALESCE(c.metadata ?| ` + serverHeldKeys + `,false),
		COALESCE(s.deleted_at IS NOT NULL,false),
		COALESCE(c.state='complete' AND c.result IS NOT NULL AND s.conversation_id IS NOT NULL AND COALESCE(c.result_revision,s.revision)<=s.flushed,false),
		COALESCE(s.conversation_id,''),` + stoppedBy + `,
		c.staging_purge_at IS NOT NULL OR COALESCE(s.deleted_at IS NOT NULL AND c.object_uri IS NOT NULL,false)
		FROM c LEFT JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 ORDER BY c.chunk_key`

type cancelPart struct {
	Key, Session string
	// Server is audio that another server record holds too.
	Server, Deleted, Published bool
	Conversation               string
	Stopped, Owed              bool
}

// stopSQL ends chunks without a published text. Every worker needs a reserved row to settle, so a
// late result finds none and is dropped. The cleanup erases the staged copy under the owner's
// erase gate, once a worker that already sent the audio can no longer write beside it.
const stopSQL = `UPDATE session_chunks c SET
		state=CASE WHEN c.state='silent' THEN c.state ELSE 'failed' END,
		settled_at=CASE WHEN c.state='silent' THEN c.settled_at ELSE COALESCE(c.settled_at,statement_timestamp()) END,
		paid=c.paid OR (c.state='reserved' AND c.authorized_at IS NOT NULL),
		result=NULL,result_revision=NULL,lease_until=NULL,allowance_deadline=NULL,staging_purge_if_refused_at=NULL,
		reservation=CASE WHEN c.authorized_at IS NOT NULL THEN c.reservation END,
		reserved_at=CASE WHEN c.authorized_at IS NOT NULL THEN c.reserved_at END,
		staging_purge_at=COALESCE(c.staging_purge_at,CASE WHEN c.authorized_at IS NOT NULL AND c.lease_until IS NOT NULL
			THEN GREATEST(statement_timestamp(),LEAST(c.lease_until,statement_timestamp()+interval '15 minutes'))
			ELSE statement_timestamp() END),
		metadata=(COALESCE(c.metadata,'{}'::jsonb)-'second_error_due'-'vendor_job'-'speech_due')
			||jsonb_build_object('owner_cancelled',COALESCE(c.metadata->'owner_cancelled','[]'::jsonb)||to_jsonb($2::text))
		WHERE c.uid=$1 AND c.chunk_key=ANY($3)
		RETURNING COALESCE(c.metadata->>'free_period','')`

// settleStoppedSQL takes back the revisions of text that is gone. Text of other uploads still
// publishes. A session left with nothing is empty, and publication removes its placeholder: the
// new intake time puts it among the sessions that publication looks at first.
const settleStoppedSQL = `UPDATE sessions s SET revision=s.flushed,dirty_since=NULL,
		last_chunk_at=CASE WHEN s.flushed=0 AND ` + noActiveChunks + ` THEN clock_timestamp() ELSE s.last_chunk_at END
		WHERE s.uid=$1 AND s.session_id=ANY($2) AND s.deleted_at IS NULL AND s.empty_at IS NULL
		  AND NOT EXISTS (SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
			AND c.result IS NOT NULL AND COALESCE(c.result_revision,s.revision)>s.flushed)`

var errCancelMoved = errors.New("upload moved while it was being locked")

// CancelUpload stops an upload for the owner who deleted it. It commits on one side of a
// publication: either the text was published first, and its conversation is named, or it never
// is. A repeated call changes nothing and reports the erasure.
func (s *Store) CancelUpload(ctx context.Context, a queue.Admitting, handle string) (Cancellation, error) {
	if err := a.Err(); err != nil {
		return Cancellation{}, err
	}
	var out Cancellation
	var periods []string
	for try := 1; ; try++ {
		err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) (err error) {
			out, periods, err = cancelUpload(ctx, tx, a.Tenant(), handle)
			return err
		})
		if err == nil {
			break
		}
		if !contended(err) {
			return Cancellation{}, err
		}
		if try == cancelTries || ctx.Err() != nil {
			return Cancellation{Outcome: CancelBusy}, nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	for _, period := range slices.Compact(slices.Sorted(slices.Values(periods))) {
		if period != "" {
			s.releaseSettled(ctx, a, period)
		}
	}
	return out, nil
}

// contended is a lock that another worker holds, or a session that changed under the request.
func contended(err error) bool {
	failure, ok := errors.AsType[*pgconn.PgError](err)
	return errors.Is(err, errCancelMoved) || ok && (failure.Code == "55P03" || failure.Code == "40P01")
}

func cancelUpload(ctx context.Context, tx pgx.Tx, uid, handle string) (Cancellation, []string, error) {
	parts, err := lockCancel(ctx, tx, uid, handle)
	if err != nil {
		return Cancellation{}, nil, err
	}
	if len(parts) == 0 {
		out, absentErr := absentUpload(ctx, tx, uid, handle)
		return out, nil, absentErr
	}
	out := Cancellation{Outcome: CancelStopped, Erased: true}
	var stop []string
	for _, p := range parts {
		switch {
		case p.Server:
			return Cancellation{Outcome: CancelRefused}, nil, nil
		case p.Published && !p.Deleted:
			out.Outcome = CancelPublished
			out.Conversations = append(out.Conversations, p.Conversation)
		case p.Deleted || p.Stopped:
			out.Erased = out.Erased && !p.Owed
		default:
			stop = append(stop, p.Key)
			out.Erased = false
		}
	}
	out.Conversations = slices.Compact(slices.Sorted(slices.Values(out.Conversations)))
	if len(stop) == 0 {
		return out, nil, nil
	}
	periods, err := stopParts(ctx, tx, uid, handle, stop, sessionsOf(parts))
	return out, periods, err
}

// lockCancel takes, in publication's order, the owner's privacy lock, the sessions and the chunks.
// The privacy lock waits for an upload that is still staging this audio, and keeps the cleanup
// out. A session lock waits for a publication. A worker that settles takes the chunk before its
// session, so a held chunk is not waited for.
func lockCancel(ctx context.Context, tx pgx.Tx, uid, handle string) ([]cancelPart, error) {
	if _, err := tx.Exec(ctx, "SET LOCAL lock_timeout='"+cancelLockWait+"'"); err != nil {
		return nil, err
	}
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", uid); err != nil {
		return nil, err
	}
	seen, err := cancelParts(ctx, tx, uid, handle)
	if err != nil || len(seen) == 0 {
		return nil, err
	}
	locked := sessionsOf(seen)
	if _, err = tx.Exec(ctx, `SELECT FROM sessions WHERE uid=$1 AND session_id=ANY($2)
		ORDER BY session_id FOR NO KEY UPDATE`, uid, locked); err != nil {
		return nil, err
	}
	keys := make([]string, len(seen))
	for i, p := range seen {
		keys[i] = p.Key
	}
	if _, err = tx.Exec(ctx, `SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($2)
		ORDER BY chunk_key FOR UPDATE NOWAIT`, uid, keys); err != nil {
		return nil, err
	}
	parts, err := cancelParts(ctx, tx, uid, handle)
	if err == nil && !slices.Equal(locked, sessionsOf(parts)) {
		err = errCancelMoved // A closed conversation gave its chunks to the next session.
	}
	return parts, err
}

func cancelParts(ctx context.Context, tx pgx.Tx, uid, handle string) ([]cancelPart, error) {
	rows, err := tx.Query(ctx, cancelPartsSQL, uid, handle)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[cancelPart])
}

func sessionsOf(parts []cancelPart) []string {
	ids := []string{}
	for _, p := range parts {
		if p.Session != "" {
			ids = append(ids, p.Session)
		}
	}
	return slices.Compact(slices.Sorted(slices.Values(ids)))
}

// absentUpload tells an upload whose parts are still arriving from one the owner does not have.
func absentUpload(ctx context.Context, tx pgx.Tx, uid, handle string) (Cancellation, error) {
	var arriving bool
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_external_receipts
		WHERE uid=$1 AND handle=$2 AND NOT committed)`, uid, handle).Scan(&arriving)
	if arriving {
		return Cancellation{Outcome: CancelBusy}, err
	}
	return Cancellation{Outcome: CancelAbsent}, err
}

// stopParts returns the months whose claims reserved the stopped chunks' seconds.
func stopParts(ctx context.Context, tx pgx.Tx, uid, handle string, keys, sessions []string) ([]string, error) {
	rows, err := tx.Query(ctx, stopSQL, uid, handle, keys)
	if err != nil {
		return nil, err
	}
	periods, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	if _, err = tx.Exec(ctx, settleStoppedSQL, uid, sessions); err != nil {
		return nil, err
	}
	// The receipt also tells a later handback of this content that its owner deleted it.
	_, err = tx.Exec(ctx, `UPDATE session_external_receipts SET cancelled=true
		WHERE uid=$1 AND handle=$2 AND NOT cancelled`, uid, handle)
	return periods, err
}

// OwnerCancelled reports whether the owner deleted this upload before it was published. Intake
// asks under the owner's privacy lock, so a late copy of the upload stages nothing.
func (s *Store) OwnerCancelled(ctx context.Context, a queue.Admitting, handle string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var stopped bool
	err := s.pool.QueryRow(ctx, `WITH c AS MATERIALIZED (SELECT uid,metadata FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])
		SELECT EXISTS (SELECT FROM c WHERE c.uid=$1 AND `+stoppedBy+`)`, a.Tenant(), handle).Scan(&stopped)
	return stopped, err
}
