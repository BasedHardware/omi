package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A new route gets a fresh claim budget and a different one-shot grant.
// The staged generation, session, upload receipts and funding stay put.
const recoveryReset = `state='pending', attempts=0, ready_at=statement_timestamp(),
    reservation=NULL,reserved_at=NULL,lease_until=NULL,authorized_at=NULL`

// RecoverGPU transfers only a definitive, authorized failure with measured
// speech. The database attempt count, not the report, decides exhaustion.
func (s *Store) RecoverGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, maxAttempts int, terminal bool, seconds float64) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET `+recoveryReset+`,route='modulate',
        metadata=(COALESCE(c.metadata,'{}'::jsonb)-'vendor_spans'-'vendor_skip')||jsonb_build_object('gpu_recovery_seconds',$6::float8)
        FROM sessions s WHERE c.route='gpu' AND c.authorized_at IS NOT NULL AND c.result IS NULL
        AND ($5 OR c.attempts >= $4) AND $6::float8>0 AND $6<=c.capture_end_s-c.capture_start_s
        AND `+activeComputeReservation, a.Tenant(), key, token, maxAttempts, terminal, seconds)
	if err == nil && tag.RowsAffected() == 1 && s.observeRoute != nil {
		s.observeRoute(session.GPU, "failed")
		s.observeRoute(session.Modulate, "admitted")
	}
	return tag.RowsAffected() == 1, err
}

// RecoverModulate consumes a definitive empty reply or unbilled refusal.
// Charge a paid empty reply once, in the same transaction as the handoff.
// An ambiguous response must instead settle as a failure.
func (s *Store) RecoverModulate(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, paid bool) error {
	if err := a.Err(); err != nil {
		return err
	}
	uid := a.Tenant()
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		var byok bool
		err := tx.QueryRow(ctx, `UPDATE session_chunks c SET `+recoveryReset+`,route='soniox',
            metadata=c.metadata||jsonb_build_object('modulate_empty',$4::boolean)
            FROM sessions s WHERE c.route='modulate' AND c.metadata ? 'gpu_recovery_seconds'
            AND c.authorized_at IS NOT NULL AND c.result IS NULL AND `+activeComputeReservation+`
            RETURNING `+byokChunk, uid, key, token, paid).Scan(&byok)
		if errors.Is(err, pgx.ErrNoRows) {
			return session.ErrLease
		}
		if err != nil || !paid || byok {
			return err
		}
		return meterOwner(ctx, tx, uid, session.Result{Paid: true})
	})
	if err == nil && s.observeRoute != nil {
		s.observeRoute(session.Modulate, "failed")
		s.observeRoute(session.Soniox, "admitted")
	}
	return err
}

// restageGPU runs under the tenant admission lock. An empty placeholder
// may already have been discarded. Reopen it for first publication, while
// keeping an existing conversation and its revision intact.
func restageGPU(ctx context.Context, tx pgx.Tx, row *session.Chunk, object session.ObjectRef) error {
	tag, err := tx.Exec(ctx, `UPDATE sessions SET last_chunk_at=statement_timestamp(),
        initialize_started_at=CASE WHEN empty_at IS NULL THEN initialize_started_at END,empty_at=NULL
        WHERE uid=$1 AND session_id=$2 AND deleted_at IS NULL`, row.UID, row.SessionID)
	if err != nil {
		return err
	}
	if tag.RowsAffected() != 1 {
		return session.ErrDeleted
	}
	row.RetryGPU = false
	return tx.QueryRow(ctx, `UPDATE session_chunks c SET `+recoveryReset+`,
        object_uri=$3,object_generation=$4,received_at=statement_timestamp()
        WHERE c.uid=$1 AND c.chunk_key=$2 AND `+retryableGPU+`
        RETURNING `+chunkColumns, row.UID, row.Key, object.URI, object.Generation).Scan(chunkFields(row)...)
}
