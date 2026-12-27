package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const deletedBinding = `( s.deleted_at IS NOT NULL OR EXISTS(SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
 AND p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))))`

const vendorBinding = ` SELECT DISTINCT s.session_id,COALESCE(s.conversation_id,''),COALESCE(s.target_conversation_id,''),
 c.capture_start_s,c.capture_end_s,COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false),` + deletedBinding + "," + finalTry

const byChunk = ` FROM session_chunks c JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 AND c.chunk_key=$2`
const chunkBindingSQL = vendorBinding + byChunk

// Only a send with cutoff checks enabled needs the sender and the storage clock.
const timedChunkBindingSQL = vendorBinding + `,COALESCE(c.metadata->>'client_device_id',''),c.kind,c.received_at,
 COALESCE(c.metadata->>'client_platform',''),COALESCE(c.metadata->>'hold_accepted_at',''),COALESCE(c.object_generation,0)` + byChunk

// As in statusSQL, look the handle up before filtering by owner.
const uploadBindingSQL = `WITH c AS MATERIALIZED (SELECT uid,session_id,capture_start_s,capture_end_s,metadata
 FROM session_chunks WHERE upload_ids @> ARRAY[$2::text])` + vendorBinding + ` FROM c JOIN sessions s USING(uid,session_id) WHERE c.uid=$1`

// CheckVendorDeletion resolves current bindings, including a card created after
// the lease was granted. No SQL connection is held during the document read.
// A handle asks only whether its whole upload is deleted, so a cut inside one
// chunk is a no. That chunk still cannot be sent: its own check refuses it.
func (s *Store) CheckVendorDeletion(caller context.Context, a queue.Admitting, key session.IdempotencyKey, handle string) error {
	if err := a.Err(); err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(caller, 350*time.Millisecond)
	defer cancel()
	query, arg := chunkBindingSQL, string(key)
	if handle != "" {
		query, arg = uploadBindingSQL, handle
	} else if s.DeletedTimes != nil {
		query = timedChunkBindingSQL
	}
	rows, err := s.pool.Query(ctx, query, a.Tenant(), arg)
	if err != nil {
		return err
	}
	defer rows.Close()
	var ids []docstore.DeletionBinding
	var fenced, extra bool
	for rows.Next() {
		binding, deleted, scanErr := scanVendorBinding(rows, key, handle == "", query == timedChunkBindingSQL, &extra)
		if scanErr != nil {
			return scanErr
		}
		if deleted {
			fenced = true
			continue
		}
		ids = append(ids, binding)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	if len(ids) == 0 {
		if fenced {
			return session.ErrDeleted
		}
		if handle != "" {
			// Purging just one chunk cancels the receipt. Only consult this bit
			// when no session remains. A silent-only upload may have no session.
			return s.checkCancelledReceipt(ctx, a.Tenant(), handle)
		}
		return session.ErrPrivacyPending
	}
	if err := s.checkDeletionBindings(ctx, a, ids, handle); err != nil {
		return err
	}
	if extra && handle == "" {
		finalCtx, stop := context.WithTimeout(caller, 2*time.Second)
		defer stop()
		return s.checkFinal(finalCtx, a, key)
	}
	return nil
}

// scanVendorBinding adds the storage clock only for a cutoff check on a single chunk.
func scanVendorBinding(row pgx.Row, key session.IdempotencyKey, send, timed bool, extra *bool) (docstore.DeletionBinding, bool, error) {
	var sid, cid, target, platform, held string
	var deleted bool
	var binding docstore.DeletionBinding
	var sent session.Chunk
	fields := []any{&sid, &cid, &target, &binding.Start, &binding.End, &binding.Untrusted, &deleted, extra}
	if timed {
		fields = append(fields, &binding.Device, &sent.Kind, &sent.ReceivedAt, &platform, &held, &sent.Object.Generation)
	}
	if err := row.Scan(fields...); err != nil || deleted {
		return binding, deleted, err
	}
	binding.IDs, binding.Send = []string{sid, cid, target}, send
	if timed {
		var accepted *time.Time
		if at, parseErr := time.Parse(time.RFC3339Nano, held); parseErr == nil {
			accepted = &at
		} else if held != "" {
			sent.ReceivedAt = time.Time{} // Unknown receipt time cannot prove the recording date.
		}
		binding.Key = string(key)
		binding.Stored = storedAt(sent.Object.Generation)
		binding.Unproven, binding.Arrived = sentBy(sent, platform, binding.Device, accepted)
	}
	return binding, false, nil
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
	// A temporary time check refunds even the last reservation. Keep its final-try marker and budget debit.
	terminal := "(" + finalTry + " AND NOT $8)"
	var extra bool
	var charged string // the month whose claim reserved the chunk's seconds
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks c SET
 state=CASE WHEN $4 OR `+terminal+` THEN 'failed' ELSE 'pending' END,
 settled_at=CASE WHEN $4 OR `+terminal+` THEN statement_timestamp() END,
 attempts=attempts-CASE WHEN $4 OR `+terminal+` THEN 0 ELSE 1 END,
 metadata=CASE WHEN $5 OR NOT EXISTS(SELECT FROM soniox_staging j WHERE j.path=metadata->>'vendor_job'
   AND j.retry_at > statement_timestamp()+`+refusalPause+`+interval '2 minutes') THEN metadata-'vendor_job' ELSE metadata END,
 paid=paid OR $5,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
 ready_at=statement_timestamp()+`+refusalPause+`
 FROM (SELECT 0.8+0.4*random() AS jitter) spread
 WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved'
 AND route IN ('modulate','soniox') AND result IS NULL AND (authorized_at IS NOT NULL)=$6
 RETURNING COALESCE(metadata->>'free_period',''),`+terminal,
		a.Tenant(), l.Chunk.Key, l.Reservation(), deleted, stage == AfterReply, stage != BeforeGrant, longest, errors.Is(cause, docstore.ErrTimeWaiting)).Scan(&charged, &extra)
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
	err := s.CheckVendorDeletion(ctx, a, key, "")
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
		s.ObserveDeletion(string(stage), outcome)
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
