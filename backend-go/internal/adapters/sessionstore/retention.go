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
func (s *Store) authorizeNative(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (granted bool, err error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return false, err
	}
	defer rollbackSession(ctx, tx, &err)
	const lock = `SELECT s.target_conversation_id FROM session_chunks c, sessions s
		WHERE s.kind='native_record' AND c.authorized_at IS NULL AND ` + activeComputeReservation + ` FOR UPDATE OF c`
	var target string
	err = tx.QueryRow(ctx, lock, a.Tenant(), key, token).Scan(&target)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if err = s.checkTargets(ctx, a, []string{target}); errors.Is(err, session.ErrRetained) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	const grant = authorizeSQL + ` AND s.kind='native_record' AND s.target_conversation_id=$4`
	tag, err := tx.Exec(ctx, grant, a.Tenant(), key, token, target)
	if err != nil || tag.RowsAffected() != 1 {
		return false, err
	}
	err = tx.Commit(ctx)
	return err == nil, err
}

func (s *Store) computeAllowed(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	if s.NativeDocs == nil {
		return true, nil
	}
	var id string
	err := s.pool.QueryRow(ctx, `SELECT s.target_conversation_id FROM session_chunks c, sessions s
 WHERE s.kind='native_record' AND `+activeComputeReservation, a.Tenant(), key, token).Scan(&id)
	if errors.Is(err, pgx.ErrNoRows) {
		return true, nil
	}
	if err != nil {
		return false, err
	}
	err = s.checkTargets(ctx, a, []string{id})
	if errors.Is(err, session.ErrRetained) {
		return false, nil
	}
	return err == nil, err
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
