package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var (
	// ErrRetryRefused indicates the recording is no longer eligible for retry.
	ErrRetryRefused = errors.New("recording unavailable")
	// ErrRetryCap indicates the retry allowance is exhausted.
	ErrRetryCap = errors.New("recording retry limit reached")
)

// RetryWriter updates the bound conversation before releasing the session lock.
type RetryWriter interface {
	RecordingState(context.Context, queue.Admitting, session.Session, string) error
}

// OwnerRetried serializes owner taps against publication, deletion and allowance changes.
// An acknowledgement is not a second grant. A new failure is needed to spend the next one.
func (s *Store) OwnerRetried(ctx context.Context, a queue.Admitting, cid string, limit float64, w RetryWriter) (err error) {
	if err := a.Err(); err != nil {
		return err
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return err
	}
	defer rollbackSession(ctx, tx, &err)
	if err = s.retryLocked(ctx, tx, a, cid, limit, w); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

func (s *Store) retryLocked(ctx context.Context, tx pgx.Tx, a queue.Admitting, cid string, limit float64, w RetryWriter) error {
	uid := a.Tenant()
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, "SELECT FROM queue_tenants WHERE uid=$1 FOR NO KEY UPDATE", uid); err != nil {
		return err
	}
	var sid string
	err := tx.QueryRow(ctx, "SELECT session_id FROM sessions WHERE uid=$1 AND conversation_id=$2 AND deleted_at IS NULL FOR NO KEY UPDATE", uid, cid).Scan(&sid)
	if errors.Is(err, pgx.ErrNoRows) {
		return session.ErrDeleted
	}
	if err != nil {
		return err
	}
	row, _, err := readSession(ctx, tx, uid, sid, true)
	if err != nil {
		return err
	}
	var state string
	var count int
	err = tx.QueryRow(ctx, `SELECT state,owner_retries FROM recordings WHERE uid=$1 AND span_id=$2 AND session_id=$3 AND engine='go' FOR UPDATE`, uid, cid, sid).Scan(&state, &count)
	if errors.Is(err, pgx.ErrNoRows) {
		return ErrRetryRefused
	}
	if err != nil {
		return err
	}
	if err = s.retryAllowed(ctx, a, cid, sid); err != nil {
		return err
	}
	if state == "transcribing" && count > 0 && !row.Drained {
		return nil
	}
	if state != "failed" || !row.Empty {
		return ErrRetryRefused
	}
	if count >= 2 {
		return ErrRetryCap
	}
	if err = s.reopenOwner(ctx, tx, a, row, limit); err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, `UPDATE recordings SET state='transcribing',reason='',owner_retries=owner_retries+1,observed_at=clock_timestamp(),deadline_at=clock_timestamp()+interval '10 minutes' WHERE uid=$1 AND span_id=$2`, uid, cid); err != nil {
		return err
	}
	if _, err = tx.Exec(ctx, "UPDATE sessions SET empty_at=NULL,last_chunk_at=clock_timestamp() WHERE uid=$1 AND session_id=$2", uid, sid); err != nil {
		return err
	}
	return w.RecordingState(ctx, a, row, "transcribing")
}

func (s *Store) retryAllowed(ctx context.Context, a queue.Admitting, cid, sid string) error {
	return s.Plans.Docs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		ok, err := mayStore(tx)
		if err != nil {
			return err
		}
		if !ok {
			return session.ErrDeleted
		}
		var m map[string]any
		found, err := tx.Get([]string{"conversations", cid}, &m)
		if err != nil {
			return err
		}
		if !found || m["deleted"] == true || m["discarded"] == true || m["legal_hold"] == true || session.RetainedCapture(m) || m["go_recording_session"] != sid {
			return session.ErrDeleted
		}
		return nil
	})
}

const retryPieces = `SELECT c.chunk_key,c.object_uri,c.object_generation,c.capture_start_s,c.capture_end_s
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE c.uid=$1 AND c.session_id=$2 AND c.state='failed' AND c.result IS NULL AND c.result_revision IS NULL
 AND c.route IS NOT NULL AND ` + copyKept + ` AND ` + samePrivacy + ` AND ` + commonRecoveryFences + ` FOR UPDATE OF c`

func (s *Store) reopenOwner(ctx context.Context, tx pgx.Tx, a queue.Admitting, row session.Session, limit float64) error {
	uid := row.UID
	rows, err := tx.Query(ctx, retryPieces, uid, row.ID)
	if err != nil {
		return err
	}
	var chunks []session.Chunk
	var bindings []docstore.DeletionBinding
	var seconds float64
	for rows.Next() {
		c := session.Chunk{UID: uid, SessionID: row.ID}
		b := docstore.DeletionBinding{IDs: []string{row.ID, row.ConversationID}, Send: true}
		if err = rows.Scan(&c.Key, &c.Object.URI, &c.Object.Generation, &b.Start, &b.End); err != nil {
			rows.Close()
			return err
		}
		chunks = append(chunks, c)
		bindings = append(bindings, b)
		seconds += b.End - b.Start
	}
	if err = rows.Err(); err != nil {
		return err
	}
	var failed int
	if err = tx.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE uid=$1 AND session_id=$2 AND state='failed'", uid, row.ID).Scan(&failed); err != nil {
		return err
	}
	if len(chunks) != failed || len(chunks) == 0 || seconds <= 0 {
		return ErrRetryRefused
	}
	if err = s.checkDeletionBindings(ctx, a, bindings, ""); err != nil {
		return err
	}
	copies, err := s.Copies.Stored(ctx, a, chunks)
	if err != nil {
		return err
	}
	if len(copies) != len(chunks) {
		return ErrRetryRefused
	}
	for _, status := range copies {
		if status != session.CopyStored {
			return ErrRetryRefused
		}
	}
	if err = reserveOwner(ctx, tx, seconds, limit); err != nil {
		return err
	}
	for _, c := range chunks {
		_, err = tx.Exec(ctx, `UPDATE session_chunks SET state='pending',reservation=NULL,reserved_at=NULL,lease_until=NULL,authorized_at=NULL,settled_at=NULL,paid=false,ready_at=clock_timestamp(),attempts=0,
 metadata=(COALESCE(metadata,'{}'::jsonb)-'vendor_job'-'failure_reason'-'second_error_due')||'{"vendor_resend":"owner","phone_retry":true}'::jsonb
 WHERE uid=$1 AND chunk_key=$2`, uid, c.Key)
		if err != nil {
			return err
		}
		if err = retake(ctx, tx, uid, string(c.Key)); err != nil {
			return err
		}
	}
	return nil
}

// RetryInstalled keeps the endpoint dark until both manual migrations are installed.
func (s *Store) RetryInstalled(ctx context.Context) bool {
	var ok bool
	return s.RecordingInstalled(ctx) && s.pool.QueryRow(ctx, `SELECT to_regclass('recording_retry_budget') IS NOT NULL
 AND EXISTS(SELECT FROM schema_sessionstore WHERE name='029_owner_retry.sql')`).Scan(&ok) == nil && ok
}
