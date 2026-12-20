package sessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CheckNative checks distinct recording targets before staging and again
// against the canonical chunks inside admission, including receipt replays.
func (s *Store) CheckNative(ctx context.Context, a queue.Admitting, chunks []session.Chunk) error {
	if s.NativeDocs == nil {
		return nil
	}
	var targets []string
	for _, chunk := range chunks {
		var meta session.Metadata
		if json.Unmarshal(chunk.Metadata, &meta) != nil || meta.ConversationID == "" || meta.UntrustedCapture {
			return session.ErrInvalid
		}
		if !slices.Contains(targets, meta.ConversationID) {
			targets = append(targets, meta.ConversationID)
		}
	}
	return s.checkTargets(ctx, a, targets)
}

func (s *Store) checkTargets(ctx context.Context, a queue.Admitting, targets []string) error {
	return s.NativeDocs.ReadTenant(ctx, a, func(tx docstore.TenantReadTx) error {
		for _, id := range targets {
			var fields map[string]any
			if _, err := tx.Get([]string{"conversations", id}, &fields); err != nil {
				return err
			}
			if session.RetainedCapture(fields) {
				return session.ErrRetained
			}
		}
		return nil
	})
}

// Wait for the reservation lock before taking the Firestore snapshot. The
// final update checks the lease, policy and same target again after that I/O.
// A marker after the snapshot can still race SQL commit, so dispatch rechecks.
func (s *Store) authorizeFenced(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (granted bool, err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer rollbackSession(ctx, tx, &err)
	const lock = `SELECT s.kind,s.target_conversation_id,s.journal_generation FROM session_chunks c, sessions s
        WHERE (s.kind='native_record' OR s.journal_generation IS NOT NULL)
        AND c.authorized_at IS NULL AND c.gpu_first_check_token IS DISTINCT FROM c.reservation
        AND ` + activeComputeReservation + ` FOR UPDATE OF c`
	var kind string
	var target *string
	var generation *int64
	err = tx.QueryRow(ctx, lock, a.Tenant(), key, token).Scan(&kind, &target, &generation)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if err = s.JournalOpen(ctx, a, generation); err != nil {
		return false, err
	}
	native := kind == "native_record" && s.NativeDocs != nil
	if native {
		if target == nil {
			return false, session.ErrInvalid
		}
		if err = s.checkTargets(ctx, a, []string{*target}); errors.Is(err, session.ErrRetained) {
			return false, nil
		}
		if err != nil {
			return false, err
		}
	}
	const grant = `UPDATE session_chunks c SET authorized_at=statement_timestamp(),
        gpu_first_check_token=CASE WHEN $7 AND c.route='gpu' THEN c.reservation END
        FROM sessions s WHERE c.authorized_at IS NULL AND c.gpu_first_check_token IS DISTINCT FROM c.reservation
        AND ` + activeComputeReservation + ` AND s.kind=$4 AND s.target_conversation_id IS NOT DISTINCT FROM $5
        AND s.journal_generation IS NOT DISTINCT FROM $6`
	tag, err := tx.Exec(ctx, grant, a.Tenant(), key, token, kind, target, generation, native)
	if err != nil || tag.RowsAffected() != 1 {
		return false, err
	}
	err = tx.Commit(ctx)
	return err == nil, err
}

// A failed active-reservation lookup alone does not prove a funding hold.
// Refund only a live first attempt blocked by the current entitlement fence.
// Keep a revoked token until Release. Spend ambiguous first-check evidence
// so a later request cannot refund an earlier worker's permission.
func (s *Store) recordFundingHold(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, beforeDispatch bool) error {
	const record = `UPDATE session_chunks c SET
        authorized_at=CASE WHEN NOT $4 THEN c.authorized_at END,
        attempts=CASE WHEN $4 THEN c.attempts-1 ELSE c.attempts END,
        gpu_first_check_token=CASE WHEN $4 THEN c.reservation END
        FROM sessions s WHERE s.kind='native_record' AND c.route='gpu' AND c.authorized_at IS NOT NULL
        AND c.gpu_first_check_token=c.reservation AND c.result IS NULL AND NOT c.paid
        AND NOT ` + byokChunk + ` AND EXISTS (SELECT FROM queue_tenants t WHERE t.uid=$1 AND t.entitlement_check_at IS NOT NULL)
        AND ` + liveComputeReservation
	_, err := s.pool.Exec(ctx, record, a.Tenant(), key, token, beforeDispatch)
	return err
}

func (s *Store) recheckNative(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token, id string, first, beforeDispatch bool) (bool, error) {
	err := s.checkTargets(ctx, a, []string{id})
	if err != nil && !errors.Is(err, session.ErrRetained) {
		return false, err
	}
	// Old workers can allow without consuming the SQL token. Require the
	// client's independent first-attempt evidence before revoking it.
	if !first {
		return err == nil, nil
	}
	// Serialize the first decision with expiry, settlement and concurrent
	// rechecks. Consume proof before returning permission, even if the
	// caller loses our reply. A later refusal cannot undo possible dispatch.
	const decide = `UPDATE session_chunks c SET
        authorized_at=CASE WHEN $5 THEN c.authorized_at END,
        gpu_first_check_token=CASE WHEN NOT $5 THEN c.reservation END
        FROM sessions s WHERE c.route='gpu' AND c.authorized_at IS NOT NULL
        AND c.result IS NULL AND NOT c.paid AND s.kind='native_record' AND s.target_conversation_id=$4
        AND c.gpu_first_check_token=c.reservation AND ` + activeComputeReservation
	allowed := err == nil
	// Consume ambiguous evidence too. No later recheck may undo that grant.
	keepGrant := allowed || !beforeDispatch
	tag, err := s.pool.Exec(ctx, decide, a.Tenant(), key, token, id, keepGrant)
	if err != nil {
		return false, err
	}
	if tag.RowsAffected() == 0 {
		// Entitlement may have changed while Firestore was being read.
		// Only the same live reservation with unused evidence can refund.
		return false, s.recordFundingHold(ctx, a, key, token, beforeDispatch)
	}
	return allowed, nil
}

// The SQL update still compares the same Finish and eligibility after the read.
func (s *Store) finishAllowed(ctx context.Context, a queue.Admitting, id, finish string) (bool, error) {
	if s.NativeDocs == nil {
		return true, nil
	}
	var target string
	err := s.pool.QueryRow(ctx, `SELECT COALESCE(conversation_id,target_conversation_id) FROM sessions
 WHERE uid=$1 AND session_id=$2 AND finish=$3::jsonb AND finished_at IS NULL AND deleted_at IS NULL`, a.Tenant(), id, finish).Scan(&target)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	err = s.checkTargets(ctx, a, []string{target})
	if errors.Is(err, session.ErrRetained) {
		return false, nil
	}
	return err == nil, err
}

func (s *Store) commitUpload(ctx context.Context, a queue.Admitting, handle string, chunks []session.Chunk, details session.UploadDetails, plan *AudioPlan) (out admittedUpload, err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return out, err
	}
	defer rollbackSession(ctx, tx, &err)
	out, err = s.recordUpload(ctx, tx, a.Tenant(), handle, chunks, details, plan)
	if err != nil {
		return out, err
	}
	if details.Kind == session.NativeRecord {
		// A replay can name an existing chunk. Check its persisted binding.
		if err = s.CheckNative(ctx, a, out.chunks); err != nil {
			return admittedUpload{}, err
		}
	}
	if err = s.fence(ctx, tx, handle, details.AcceptBy); err != nil {
		return out, err
	}
	return out, tx.Commit(ctx)
}
