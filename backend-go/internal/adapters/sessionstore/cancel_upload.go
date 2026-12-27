package sessionstore

import (
	"context"
	"errors"
	"slices"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CancelOutcome says what an owner's request to delete an upload came to.
type CancelOutcome string

const (
	// CancelStopped means nothing of the upload is or will be in a conversation.
	CancelStopped CancelOutcome = "cancelled"
	// CancelPublished means that conversations have text of the upload, and nothing more of it is
	// on its way. Nothing changed.
	CancelPublished CancelOutcome = "already_processed"
	// CancelAbsent means the owner has no such upload.
	CancelAbsent CancelOutcome = "not_found"
	// CancelBusy means that neither is proven yet. Nothing changed, and the owner's request must
	// be repeated.
	CancelBusy CancelOutcome = "in_progress"
)

// Cancellation is the state of an upload after its owner asked to delete it.
type Cancellation struct {
	Outcome CancelOutcome
	// Erased is false while a stopped upload still has a staged copy, or the empty conversation
	// that was opened for it.
	Erased bool
	// Conversations have published text of the upload.
	Conversations []string
}

const (
	// cancelLockWait must leave the route time to answer after waiting for a publication.
	cancelLockWait  = "4s"
	cancelChunkWait = "100ms"
	cancelTries     = 3
)

// stopSQL ends chunks whose text was never written. Every worker needs a reserved row to settle, so
// a late result finds none and is dropped. The cleanup erases the staged copy under the owner's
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

// settleStoppedSQL returns a session that has no text left, and never began to write any, to the
// revision of a new one. No other session gives a revision back: a conversation that already has the
// number would take the next text for text it has. Publication then removes the empty conversation
// that was opened for it: the new intake time puts it among the sessions that publication looks at first.
const settleStoppedSQL = `UPDATE sessions s SET revision=0,dirty_since=NULL,
		last_chunk_at=CASE WHEN ` + noActiveChunks + ` THEN clock_timestamp() ELSE s.last_chunk_at END
		WHERE s.uid=$1 AND s.session_id=ANY($2) AND s.deleted_at IS NULL AND s.empty_at IS NULL
		  AND s.flushed=0 AND s.first_flush_started_at IS NULL
		  AND NOT EXISTS (SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND c.result IS NOT NULL)`

var errCancelMoved = errors.New("upload moved while it was being locked")

// CancelUpload stops an upload for the owner who deleted it, if no conversation can have its text.
// It commits on one side of a publication, and stops the whole upload or nothing of it. A repeated
// call changes nothing and reports the erasure.
func (s *Store) CancelUpload(ctx context.Context, a queue.Admitting, handle string) (Cancellation, error) {
	if err := a.Err(); err != nil {
		return Cancellation{}, err
	}
	uid := a.Tenant()
	for range cancelTries {
		var out Cancellation
		var periods []string
		err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) (err error) {
			out, periods, err = s.cancelUpload(ctx, tx, uid, handle)
			return err
		})
		if contended(err) {
			continue
		}
		if err != nil {
			return Cancellation{}, err
		}
		for _, period := range periods {
			s.releaseSettled(ctx, a, period)
		}
		return s.surviving(ctx, a, out)
	}
	return Cancellation{Outcome: CancelBusy}, nil
}

// contended is a lock that another worker holds, or a session that changed under the request.
func contended(err error) bool {
	failure, ok := errors.AsType[*pgconn.PgError](err)
	return errors.Is(err, errCancelMoved) || ok && (failure.Code == "55P03" || failure.Code == "40P01")
}

// surviving names the conversations that hold the words now. A merge moves them to another one, and
// a deletion that is still on its way here takes them.
func (s *Store) surviving(ctx context.Context, a queue.Admitting, out Cancellation) (Cancellation, error) {
	if out.Outcome != CancelPublished {
		return out, nil
	}
	if s.NativeDocs == nil {
		return Cancellation{}, session.ErrInvalid
	}
	uid := a.Tenant()
	var live []string
	err := s.NativeDocs.FencedRead(ctx, a, uid, func(read *docstore.Tx) error {
		live = nil
		for _, id := range out.Conversations {
			kept, err := read.SurvivingConversation(uid, id)
			if err != nil {
				return err
			}
			if kept != "" {
				live = append(live, kept)
			}
		}
		return nil
	})
	if err != nil {
		return Cancellation{}, err
	}
	if len(live) == 0 {
		return Cancellation{Outcome: CancelBusy}, nil
	}
	slices.Sort(live)
	out.Conversations = slices.Compact(live)
	return out, nil
}

func (s *Store) cancelUpload(ctx context.Context, tx pgx.Tx, uid, handle string) (Cancellation, []string, error) {
	parts, err := s.lockCancel(ctx, tx, uid, handle)
	if err != nil {
		return Cancellation{}, nil, err
	}
	if len(parts) == 0 {
		out, absentErr := absentUpload(ctx, tx, uid, handle)
		return out, nil, absentErr
	}
	out, stop := judge(parts)
	if len(stop) == 0 {
		return out, nil, nil
	}
	periods, err := stopParts(ctx, tx, uid, handle, stop, sessionsOf(parts))
	return out, periods, err
}

// lockCancel takes, in admission's and publication's order, the owner's privacy lock, the tenant,
// the sessions and the chunks. The privacy lock waits for an upload that is still staging this
// audio, and keeps the cleanup out. The tenant lock keeps out a release that has already picked a
// chunk. A session lock waits for a publication. A worker that settles takes the chunk before its
// session, so a held chunk is waited for only briefly.
func (s *Store) lockCancel(ctx context.Context, tx pgx.Tx, uid, handle string) ([]cancelPart, error) {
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
	// The owner may delete audio whatever their settings refuse to add.
	if err = s.lockOwner(ctx, tx, uid, "false"); err != nil {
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
	if _, err = tx.Exec(ctx, "SET LOCAL lock_timeout='"+cancelChunkWait+"'"); err != nil {
		return nil, err
	}
	if _, err = tx.Exec(ctx, `SELECT FROM session_chunks WHERE uid=$1 AND chunk_key=ANY($2)
		ORDER BY chunk_key FOR UPDATE`, uid, keys); err != nil {
		return nil, err
	}
	parts, err := cancelParts(ctx, tx, uid, handle)
	if err == nil && !slices.Equal(locked, sessionsOf(parts)) {
		err = errCancelMoved // A closed conversation gave its chunks to the next session.
	}
	return parts, err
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

// stopParts returns the months whose claims got the stopped chunks' seconds back.
func stopParts(ctx context.Context, tx pgx.Tx, uid, handle string, keys, sessions []string) ([]string, error) {
	rows, err := tx.Query(ctx, stopSQL, uid, handle, keys)
	if err != nil {
		return nil, err
	}
	periods, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	periods = slices.DeleteFunc(slices.Compact(slices.Sorted(slices.Values(periods))), func(period string) bool { return period == "" })
	for _, period := range periods {
		if _, err = tx.Exec(ctx, settleReservedSQL, uid, period, grantKey+period); err != nil {
			return nil, err
		}
	}
	if _, err = tx.Exec(ctx, settleStoppedSQL, uid, sessions); err != nil {
		return nil, err
	}
	// The receipt also tells a later handback of this content that its owner deleted it.
	_, err = tx.Exec(ctx, `UPDATE session_external_receipts SET cancelled=true
		WHERE uid=$1 AND handle=$2 AND NOT cancelled`, uid, handle)
	return periods, err
}

// UploadFence tells whether the owner deleted this upload before its text was written, and whether
// one of its chunks still waits for an erasure that an owner's request began. Intake asks under the
// owner's privacy lock, so a late copy of a deleted upload stages nothing, and no new copy joins one
// that is about to be erased.
func (s *Store) UploadFence(ctx context.Context, a queue.Admitting, handle string, keys []session.IdempotencyKey) (deleted, erasing bool, err error) {
	if err = a.Err(); err != nil {
		return false, false, err
	}
	err = s.pool.QueryRow(ctx, uploadFenceSQL, a.Tenant(), handle, keys).Scan(&deleted, &erasing)
	return deleted, erasing, err
}

// refuseStopped keeps a deleted upload deleted on every way in. It turns another upload of that
// audio away until its old copies are erased, because the erasure takes every copy of the chunk.
func refuseStopped(ctx context.Context, tx pgx.Tx, handle string, row session.Chunk) error {
	if row.Kind != session.ExternalUpload {
		return nil
	}
	var stopped, erasing bool
	err := tx.QueryRow(ctx, "SELECT "+stoppedBy+",c.state='failed' AND "+ownerStopped+" AND "+stagedLeft+`
		FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$3`, row.UID, handle, row.Key).Scan(&stopped, &erasing)
	switch {
	case err == nil && stopped:
		return session.ErrDeleted
	case err == nil && erasing:
		return session.ErrPrivacyPending
	}
	return err
}

// skipInitialization leaves a session whose last upload was deleted after the caller read it. Without
// an attempt of its own to recover, the session can close as empty at once.
func skipInitialization(ctx context.Context, tx pgx.Tx, row session.Session, keep bool) error {
	if !keep {
		if err := clearInitialization(ctx, tx, row); err != nil {
			return err
		}
	}
	return tx.Commit(ctx)
}
