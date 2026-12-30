package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const deletedBinding = `( s.deleted_at IS NOT NULL OR EXISTS(SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
 AND p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))))`

const vendorBinding = ` SELECT DISTINCT s.session_id,COALESCE(s.conversation_id,''),COALESCE(s.target_conversation_id,''),
 c.capture_start_s,c.capture_end_s,COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false),` + deletedBinding + "," + finalTry + ",COALESCE(c.metadata->>'vendor_resend'='owner',false)"

const chunkBindingSQL = vendorBinding + ` FROM session_chunks c JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 AND c.chunk_key=$2`

// As in statusSQL, look the handle up before filtering by owner.
const uploadBindingSQL = `WITH c AS MATERIALIZED (SELECT uid,session_id,capture_start_s,capture_end_s,metadata
 FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])` + vendorBinding + ` FROM c JOIN sessions s USING(uid,session_id) WHERE c.uid=$1`

// CheckVendorDeletion resolves current bindings, including a card created after
// the lease was granted. No SQL connection is held during the document read.
// A handle asks only whether its whole upload is deleted, so a cut inside one
// chunk is a no. That chunk still cannot be sent: its own check refuses it.
func (s *Store) CheckVendorDeletion(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, handle string) error {
	_, err := s.checkVendorDeletion(ctx, a, key, handle)
	return err
}

// Only CheckVendorSend exports the reason, and only for an unavailable check.
// The pool, query and document reads share the original deadline.
func (s *Store) checkVendorDeletion(parent context.Context, a queue.Admitting, key session.IdempotencyKey, handle string) (string, error) {
	if err := a.Err(); err != nil {
		return "other", err
	}
	ctx, cancel := context.WithTimeout(parent, 350*time.Millisecond)
	defer cancel()
	conn, err := s.pool.Acquire(ctx)
	if err != nil {
		return deletionFailure(parent, ctx, "postgres_wait", err), err
	}
	ids, fenced, extra, ownerRetry, err := deletionBindings(ctx, conn, a.Tenant(), key, handle)
	if err != nil {
		return deletionFailure(parent, ctx, "postgres_query_timeout", err), err
	}
	if len(ids) == 0 {
		if fenced {
			return "", session.ErrDeleted
		}
		if handle != "" {
			// Purging just one chunk cancels the receipt. Only consult this bit
			// when no session remains. A silent-only upload may have no session.
			return "other", s.checkCancelledReceipt(ctx, a.Tenant(), handle)
		}
		return "other", session.ErrPrivacyPending
	}
	if err := s.checkDeletionBindings(ctx, a, ids, handle); err != nil {
		if s.ReadDeletion == nil {
			return "other", err
		}
		return deletionFailure(parent, ctx, "firestore_timeout", err), err
	}
	if handle != "" {
		return "", nil
	}
	if ownerRetry {
		if err := s.checkRetryBinding(parent, a, ids, fenced); err != nil {
			return deletionFailure(parent, parent, "other", err), err
		}
		return "", nil
	}
	if extra {
		finalCtx, stop := context.WithTimeout(parent, 2*time.Second)
		defer stop()
		if err := s.checkFinal(finalCtx, a, key); err != nil {
			return deletionFailure(parent, finalCtx, "other", err), err
		}
	}
	return "", nil
}

func (s *Store) checkRetryBinding(ctx context.Context, a queue.Admitting, ids []docstore.DeletionBinding, fenced bool) error {
	if fenced || len(ids) != 1 || ids[0].IDs[1] == "" {
		return session.ErrDeleted
	}
	return s.retryAllowed(ctx, a, ids[0].IDs[1], ids[0].IDs[0])
}

func (s *Store) checkDeletionBindings(ctx context.Context, a queue.Admitting, ids []docstore.DeletionBinding, handle string) error {
	if s.ReadDeletion == nil {
		return session.ErrPrivacyPending
	}
	gone, err := s.ReadDeletion(ctx, a, ids)
	if handle != "" && (errors.Is(err, docstore.ErrSpanOverlap) || errors.Is(err, docstore.ErrSpanUnknown)) {
		return nil
	}
	if err != nil {
		return err
	}
	if gone {
		return session.ErrDeleted
	}
	return nil
}

func deletionBindings(ctx context.Context, conn *pgxpool.Conn, uid string, key session.IdempotencyKey, handle string) (ids []docstore.DeletionBinding, fenced, extra, ownerRetry bool, err error) {
	defer conn.Release()
	query, arg := chunkBindingSQL, string(key)
	if handle != "" {
		query, arg = uploadBindingSQL, handle
	}
	rows, err := conn.Query(ctx, query, uid, arg)
	if err != nil {
		return nil, false, false, false, err
	}
	defer rows.Close()
	for rows.Next() {
		var sid, cid, target string
		var deleted bool
		var binding docstore.DeletionBinding
		if err = rows.Scan(&sid, &cid, &target, &binding.Start, &binding.End, &binding.Untrusted, &deleted, &extra, &ownerRetry); err != nil {
			return nil, false, false, false, err
		}
		if deleted {
			fenced = true
			continue
		}
		binding.IDs, binding.Send = []string{sid, cid, target}, handle == ""
		ids = append(ids, binding)
	}
	return ids, fenced, extra, ownerRetry, rows.Err()
}

// VendorStage identifies the grant and payment state at a deletion check.
type VendorStage string

// Only AfterReply can represent a billable provider call.
const (
	BeforeGrant      VendorStage = "before"
	BeforeSonioxPost VendorStage = "soniox_post"
	AfterReply       VendorStage = "after"
)

// refusalPause is half the age since intake, from 2.5 seconds to $7, times the jitter.
const refusalPause = `make_interval(secs=>spread.jitter*LEAST($7::float8,GREATEST(2.5,EXTRACT(EPOCH FROM statement_timestamp()-received_at)/2)))`

// RefuseVendor closes a deleted reservation or refunds an unresolved privacy
// check. One missed read must not park live audio for long: only a state that
// needs a change to the card waits up to 15 minutes, the rest up to 2.
// A saved Soniox job is kept only if it outlives the pause, or the sweep would
// delete the job that the next pass resumes.
// A provider reply is not owner usage. Never store its text on this path.
func (s *Store) RefuseVendor(ctx context.Context, a queue.Admitting, l Lease, cause error, stage VendorStage) error {
	if err := a.Err(); err != nil {
		return err
	}
	deleted := errors.Is(cause, session.ErrDeleted)
	longest := 100.0
	switch {
	case errors.Is(cause, ErrServerTextOff):
		longest = serverTextPause.Seconds()
	case UnsettledDeletion(cause):
		longest = 750
	}
	var extra bool
	var charged string // the month whose claim reserved the chunk's seconds
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks c SET
 state=CASE WHEN $4 OR `+finalTry+` THEN 'failed' ELSE 'pending' END,
 settled_at=CASE WHEN $4 OR `+finalTry+` THEN statement_timestamp() END,
 attempts=attempts-CASE WHEN $4 OR `+finalTry+` THEN 0 ELSE 1 END,
 metadata=CASE WHEN $5 OR NOT EXISTS(SELECT FROM soniox_staging j WHERE j.path=metadata->>'vendor_job'
   AND j.retry_at > statement_timestamp()+`+refusalPause+`+interval '2 minutes') THEN metadata-'vendor_job' ELSE metadata END,
 paid=paid OR $5,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
 ready_at=statement_timestamp()+`+refusalPause+`
 FROM (SELECT 0.8+0.4*random() AS jitter) spread
 WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved'
 AND route IN ('modulate','soniox') AND result IS NULL AND (authorized_at IS NOT NULL)=$6
 RETURNING COALESCE(metadata->>'free_period',''),`+finalTry,
		a.Tenant(), l.Chunk.Key, l.Reservation(), deleted, stage == AfterReply, stage != BeforeGrant, longest).Scan(&charged, &extra)
	if errors.Is(err, pgx.ErrNoRows) {
		return session.ErrLease
	}
	if err != nil {
		return err
	}
	if stage == AfterReply {
		s.observeResent(settledAudio{l.Chunk.Route, l.Chunk.CaptureEnd - l.Chunk.CaptureStart, false}, true)
	}
	if extra && stage == BeforeGrant {
		s.finalOutcome("before_grant", 1)
	} else if extra {
		s.finalOutcome("failed_again", 1)
	}
	if (deleted || extra) && charged != "" {
		s.releaseSettled(ctx, a, charged)
	}
	return nil
}

// The last chunk may already have been purged from a committed upload.
func (s *Store) checkCancelledReceipt(ctx context.Context, uid, handle string) error {
	var cancelled bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_external_receipts
    WHERE uid=$1 AND handle=$2 AND cancelled)`, uid, handle).Scan(&cancelled)
	if err != nil {
		return err
	}
	if cancelled {
		return session.ErrDeleted
	}
	return nil
}

// CheckSonioxPost also covers each retry after an unbilled rate limit.
func (s *Store) CheckSonioxPost(ctx context.Context, a queue.Admitting, key string) error {
	return s.CheckVendorSend(ctx, a, session.IdempotencyKey(key), BeforeSonioxPost)
}

// CheckVendorSend classifies every refusal other than a deletion as pending.
func (s *Store) CheckVendorSend(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, stage VendorStage) error {
	reason, err := s.checkVendorDeletion(ctx, a, key, "")
	outcome := "allow"
	deleted := errors.Is(err, session.ErrDeleted)
	switch {
	case deleted:
		outcome = "deleted"
	case errors.Is(err, docstore.ErrSpanOverlap):
		outcome = "span_overlap"
	case errors.Is(err, docstore.ErrSpanUnknown):
		outcome = "span_unknown"
	case errors.Is(err, docstore.ErrSendBlocked), errors.Is(err, errFinalRefused):
		outcome = "send_blocked"
	case errors.Is(err, docstore.ErrPath):
		outcome = "invalid_binding"
	case err != nil:
		outcome = "unavailable"
	}
	if s.ObserveDeletion != nil {
		s.ObserveDeletion(string(stage), outcome, reason)
	}
	if err == nil && stage != AfterReply {
		// Sound already sent cannot be called back. Before a send, it waits.
		err = s.CheckServerText(ctx, a, "vendor")
	}
	if err != nil && !deleted {
		return errors.Join(session.ErrPrivacyPending, err)
	}
	return err
}

// UnsettledDeletion reports a binding that a repeated read cannot resolve
// soon. Its reply holds audio that may be deleted, so nobody should wait on it.
func UnsettledDeletion(err error) bool {
	return errors.Is(err, docstore.ErrSpanOverlap) || errors.Is(err, docstore.ErrSpanUnknown) || errors.Is(err, docstore.ErrPath) ||
		errors.Is(err, docstore.ErrSendBlocked) || errors.Is(err, errFinalRefused)
}
