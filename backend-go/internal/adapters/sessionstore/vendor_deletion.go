package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CheckVendorDeletion resolves current bindings, including a card created after
// the lease was granted. No SQL connection is held during the document read.
func (s *Store) CheckVendorDeletion(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, handle string) error {
	if err := a.Err(); err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, 350*time.Millisecond)
	defer cancel()
	match := "c.chunk_key=$2"
	arg := string(key)
	if handle != "" {
		if err := s.checkCancelledReceipt(ctx, a.Tenant(), handle); err != nil {
			return err
		}
		match = "c.upload_ids @> ARRAY[$2::text]"
		arg = handle
	}
	rows, err := s.pool.Query(ctx, `SELECT DISTINCT s.session_id,COALESCE(s.conversation_id,''),COALESCE(s.target_conversation_id,''),
 s.deleted_at IS NOT NULL OR EXISTS(SELECT FROM session_privacy_purges p WHERE p.uid=s.uid
 AND p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 FROM session_chunks c JOIN sessions s USING(uid,session_id) WHERE c.uid=$1 AND `+match, a.Tenant(), arg)
	if err != nil {
		return err
	}
	defer rows.Close()
	var ids []string
	for rows.Next() {
		var sid, cid, target string
		var deleted bool
		if err = rows.Scan(&sid, &cid, &target, &deleted); err != nil {
			return err
		}
		if deleted {
			return session.ErrDeleted
		}
		ids = append(ids, sid, cid, target)
	}
	if err = rows.Err(); err != nil {
		return err
	}
	if len(ids) == 0 {
		if handle != "" {
			return nil // Silent uploads have no session.
		}
		return session.ErrPrivacyPending
	}
	if s.ReadDeletion == nil {
		return session.ErrPrivacyPending
	}
	gone, err := s.ReadDeletion(ctx, a, ids)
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

// RefuseVendor closes a deleted reservation or refunds a failed privacy read.
// A provider reply is not owner usage. Never store its text on this path.
func (s *Store) RefuseVendor(ctx context.Context, a queue.Admitting, l Lease, deleted bool, stage VendorStage) error {
	if err := a.Err(); err != nil {
		return err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks SET
 state=CASE WHEN $4 THEN 'failed' ELSE 'pending' END,
 settled_at=CASE WHEN $4 THEN statement_timestamp() END,
 attempts=attempts-CASE WHEN $4 THEN 0 ELSE 1 END,
 paid=paid OR $5,lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
 ready_at=statement_timestamp()+interval '2 seconds'
 WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved'
 AND route IN ('modulate','soniox') AND result IS NULL AND (authorized_at IS NOT NULL)=$6`,
		a.Tenant(), l.Chunk.Key, l.Reservation(), deleted, stage == AfterReply, stage != BeforeGrant)
	if err != nil {
		return err
	}
	if tag.RowsAffected() == 0 {
		return session.ErrLease
	}
	if stage == AfterReply {
		s.observeResent(settledAudio{l.Chunk.Route, l.Chunk.CaptureEnd - l.Chunk.CaptureStart}, true)
	}
	if deleted {
		s.releaseSettled(ctx, a.Tenant())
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

// CheckVendorSend classifies every unavailable read as temporary.
func (s *Store) CheckVendorSend(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, stage VendorStage) error {
	err := s.CheckVendorDeletion(ctx, a, key, "")
	outcome := "allow"
	deleted := errors.Is(err, session.ErrDeleted)
	if deleted {
		outcome = "deleted"
	} else if err != nil {
		outcome = "unavailable"
	}
	if s.ObserveDeletion != nil {
		s.ObserveDeletion(string(stage), outcome)
	}
	if err != nil && !deleted {
		return session.ErrPrivacyPending
	}
	return err
}
