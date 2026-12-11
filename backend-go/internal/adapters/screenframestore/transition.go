package screenframestore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const orphanCollection = "frame_upload_orphans"

func deviceOwns(row screenframes.FrameRequest, device screenframes.Device) bool {
	return row.DeviceID == device.ID && row.Generation == device.Generation
}

func transitionAllowed(row screenframes.FrameRequest, next screenframes.State, now time.Time) bool {
	if !row.Live(now) {
		return false
	}
	switch row.State {
	case screenframes.Requested, screenframes.Claimed:
		switch next {
		case screenframes.Claimed:
			return row.State == screenframes.Requested
		case screenframes.Offline, screenframes.Pruned, screenframes.Failed, screenframes.Expired, screenframes.Cancelled:
			return true
		case screenframes.Requested, screenframes.Uploaded, screenframes.Attached:
			return false
		default:
			return false
		}
	case screenframes.Uploaded:
		return next == screenframes.Failed || next == screenframes.Pruned
	case screenframes.Attached, screenframes.Offline, screenframes.Pruned, screenframes.Failed, screenframes.Expired, screenframes.Cancelled:
		return false
	default:
		return false
	}
}

// Transition applies the metadata-only device transitions. Pixel references
// are written by the dedicated upload and promotion operations.
func (s Store) Transition(ctx context.Context, call apix.Call, id string, update screenframes.StateUpdate) (screenframes.FrameRequest, error) {
	var result screenframes.FrameRequest
	now := s.now()
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		var err error
		result, err = transition(tx, owner, id, update, now)
		return err
	})
	return result, err
}

func transition(tx *docstore.Tx, owner, id string, update screenframes.StateUpdate, now time.Time) (screenframes.FrameRequest, error) {
	ref, row, err := authorizedRequest(tx, owner, id, update.Device)
	if err != nil {
		return row, err
	}
	if !transitionAllowed(row, update.State, now) || update.Storage != nil || update.ContentType != nil ||
		update.Bytes != 0 || update.State.Active() == (update.Reason != nil) {
		return row, screenframes.ErrConflict
	}
	row.State, row.Reason = update.State, update.Reason
	if row.State == screenframes.Claimed {
		row.ClaimedAt = &now
	}
	if row.Storage != nil && !row.State.Active() {
		row.Cleanup, row.CleanupNext = "pending", &now
	}
	return row, tx.Set(ref, row)
}

func authorizedRequest(tx *docstore.Tx, owner, id string, device screenframes.Device) (docstore.Ref, screenframes.FrameRequest, error) {
	if err := generation(tx, owner, device.Generation); err != nil {
		return docstore.Ref{}, screenframes.FrameRequest{}, err
	}
	ref, row, err := request(tx, owner, id)
	if err == nil && !deviceOwns(row, device) {
		err = screenframes.ErrDevice
	}
	return ref, row, err
}

func validateUpload(tx *docstore.Tx, owner, id string, device screenframes.Device, now time.Time, size int) (docstore.Ref, screenframes.FrameRequest, error) {
	ref, row, err := authorizedRequest(tx, owner, id, device)
	if err != nil {
		return ref, row, err
	}
	if row.State != screenframes.Claimed || !row.Live(now) || size < 1 || size > screenframes.MaxUploadBytes {
		return ref, row, screenframes.ErrConflict
	}
	_, total, err := quota(tx, owner, device, now)
	if err == nil && total+int64(size) > 50<<20 {
		err = screenframes.ErrConflict
	}
	return ref, row, err
}

func receipt(tx *docstore.Tx, owner, id, key, kind string, now time.Time) error {
	ref, err := ownerRef(owner, orphanCollection, digest(key))
	if err != nil {
		return err
	}
	return tx.Set(ref, map[string]any{
		"storage_id": key, "request_id": id, "cleanup_state": "pending", "cleanup_attempts": 0,
		"cleanup_next_attempt_at": now.Add(time.Hour), "created_at": now, "kind": kind,
	})
}

func acknowledge(tx *docstore.Tx, owner, key string) error {
	ref, err := ownerRef(owner, orphanCollection, digest(key))
	if err != nil {
		return err
	}
	return tx.Delete(ref)
}

// ReserveUpload checks the upload and records orphan debt before writing bytes.
func (s Store) ReserveUpload(ctx context.Context, call apix.Call, id string, device screenframes.Device, key string, size int) error {
	now := s.now()
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		if _, _, err := validateUpload(tx, owner, id, device, now, size); err != nil {
			return err
		}
		return receipt(tx, owner, id, key, "upload", now)
	})
}

// CommitUpload transfers object custody to the uploaded request.
func (s Store) CommitUpload(ctx context.Context, call apix.Call, id string, device screenframes.Device, key string, size int) (screenframes.FrameRequest, error) {
	now := s.now()
	var result screenframes.FrameRequest
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		ref, row, err := validateUpload(tx, owner, id, device, now, size)
		if err != nil {
			return err
		}
		content := "image/jpeg"
		row.State, row.UploadedAt, row.Storage, row.ContentType = screenframes.Uploaded, &now, &key, &content
		row.Bytes, row.Cleanup, row.CleanupNext = size, "pending", &now
		result = row
		if err := tx.Set(ref, row); err != nil {
			return err
		}
		return acknowledge(tx, owner, key)
	})
	return result, err
}

// AcknowledgeCleanup removes the durable displaced-object receipt.
func (s Store) AcknowledgeCleanup(ctx context.Context, call apix.Call, key string) error {
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error { return acknowledge(tx, owner, key) })
}
