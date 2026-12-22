package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ExternalUpload returns only a committed, uncancelled receipt for this
// tenant and epoch. A sealed epoch cannot authorize a replay or a new write.
// A failed GPU generation needs a fresh decode under the same manifest.
// Return a miss without deleting its binding or changing poll status.
func (s *Store) ExternalUpload(ctx context.Context, a queue.Admitting, content string, epoch int64) (string, error) {
	if err := a.Err(); err != nil {
		return "", err
	}
	var sealed bool
	var handle string
	var committed, cancelled bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_engine_seals WHERE uid=$1 AND sealed_through >= $3),
		COALESCE(r.handle,''),COALESCE(r.committed,false) AND NOT EXISTS (
            SELECT FROM session_chunks c WHERE c.uid=r.uid AND c.chunk_key=ANY(r.keys) AND `+retryableGPU+`),
        COALESCE(r.cancelled,false)
		FROM queue_tenants t LEFT JOIN session_external_receipts r
		ON t.uid=r.uid AND r.content_id=$2 AND r.epoch=$3 WHERE t.uid=$1`, a.Tenant(), content, epoch).Scan(&sealed, &handle, &committed, &cancelled)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", nil
	}
	if err != nil {
		return "", err
	}
	if sealed {
		return "", ErrEpochSealed
	}
	if cancelled {
		return "", session.ErrDeleted
	}
	if !committed {
		return "", nil
	}
	return handle, nil
}
