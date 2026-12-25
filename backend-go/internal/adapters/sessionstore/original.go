package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ExternalUpload returns only a committed, uncancelled receipt for this
// tenant and epoch. A sealed epoch cannot authorize a replay or a new write.
func (s *Store) ExternalUpload(ctx context.Context, a queue.Admitting, content string, epoch int64) (string, error) {
	if err := a.Err(); err != nil {
		return "", err
	}
	return s.lookupUpload(ctx, a, content, epoch, false)
}

// ReplayUpload allows workerd to check the surviving sessions of a partially
// purged manifest. Other receipt consumers retain their cancellation contract.
func (s *Store) ReplayUpload(ctx context.Context, a queue.Admitting, content string, epoch int64) (string, error) {
	if err := a.Err(); err != nil {
		return "", err
	}
	return s.lookupUpload(ctx, a, content, epoch, true)
}

// SurvivingUpload returns the committed receipt of an upload while any part of
// it is left. Purging one part cancels the receipt, the others keep their audio.
func (s *Store) SurvivingUpload(ctx context.Context, a queue.Admitting, content string, epoch int64) (string, error) {
	handle, err := s.ReplayUpload(ctx, a, content, epoch)
	if err != nil || handle == "" {
		return "", err
	}
	err = s.CheckVendorDeletion(ctx, a, "", handle)
	if errors.Is(err, docstore.ErrPath) {
		// The parts were merged into a card that is gone. Asking again never helps.
		return "", session.ErrDeleted
	}
	return handle, err
}

func (s *Store) lookupUpload(ctx context.Context, a queue.Admitting, content string, epoch int64, replay bool) (string, error) {
	var sealed bool
	var handle string
	var committed, cancelled bool
	err := s.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_engine_seals WHERE uid=$1 AND sealed_through >= $3),
		COALESCE(r.handle,''),COALESCE(r.committed,false),COALESCE(r.cancelled,false)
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
	if cancelled && (!replay || !committed) {
		return "", session.ErrDeleted
	}
	if !committed {
		return "", nil
	}
	return handle, nil
}
