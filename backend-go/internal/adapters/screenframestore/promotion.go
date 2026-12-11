package screenframestore

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func permanentKey(id string) string {
	return screenframes.PermanentPrefix + strings.TrimPrefix(id, "frame-")
}

func promotionRequest(tx *docstore.Tx, owner, id string, req screenframes.Promotion, now time.Time) (docstore.Ref, screenframes.FrameRequest, error) {
	ref, row, err := authorizedRequest(tx, owner, id, req.Device)
	if err != nil {
		return ref, row, err
	}
	if stringValue(row.Conversation) != req.Conversation {
		return ref, row, screenframes.ErrDevice
	}
	key := stringValue(row.Storage)
	if row.State == screenframes.Attached && key == permanentKey(id) {
		return ref, row, nil
	}
	if row.State != screenframes.Uploaded || !row.Live(now) || !screenframes.Opaque(key) ||
		!strings.HasPrefix(key, screenframes.TempPrefix) || len(key) == len(screenframes.TempPrefix) {
		return ref, row, screenframes.ErrConflict
	}
	return ref, row, nil
}

// ReservePromotion records retention debt before an object can enter the permanent bucket.
func (s Store) ReservePromotion(ctx context.Context, call apix.Call, id string, req screenframes.Promotion) (screenframes.FrameRequest, error) {
	var row screenframes.FrameRequest
	now := s.now()
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		var err error
		_, row, err = promotionRequest(tx, owner, id, req, now)
		if err != nil || row.State == screenframes.Attached {
			return err
		}
		if _, _, err := conversation(tx, owner, req.Conversation); err != nil {
			return err
		}
		return receipt(tx, owner, id, permanentKey(id), "promotion_copy", now)
	})
	return row, err
}

// Attach commits the permanent reference, photo and conversation flags atomically.
func (s Store) Attach(ctx context.Context, call apix.Call, id string, req screenframes.Promotion, key string) (screenframes.FrameRequest, error) {
	now := s.now()
	var result screenframes.FrameRequest
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		var err error
		result, err = attach(tx, owner, id, req, key, now)
		return err
	})
	return result, err
}

func attach(tx *docstore.Tx, owner, id string, req screenframes.Promotion, key string, now time.Time) (screenframes.FrameRequest, error) {
	ref, row, err := promotionRequest(tx, owner, id, req, now)
	if err != nil || row.State == screenframes.Attached {
		return row, err
	}
	conversationRef, doc, err := conversation(tx, owner, req.Conversation)
	if err != nil {
		return row, err
	}
	if key != permanentKey(id) || row.Bytes < 1 || row.Bytes > screenframes.MaxUploadBytes {
		return row, screenframes.ErrConflict
	}
	if err := stagePhoto(tx, owner, req.Conversation, row, key, doc); err != nil {
		return row, err
	}
	if err := tx.Update(conversationRef, map[string]any{"has_content": true, "has_photos": true}); err != nil {
		return row, err
	}
	if err := receipt(tx, owner, id, *row.Storage, "displaced_temporary", now); err != nil {
		return row, err
	}
	row.State, row.AttachedAt, row.Expires = screenframes.Attached, &now, row.Created
	row.Cleanup, row.CleanupNext, row.Storage = "permanent", nil, &key
	if err := tx.Set(ref, row); err != nil {
		return row, err
	}
	return row, acknowledge(tx, owner, key)
}

func stagePhoto(tx *docstore.Tx, owner, id string, row screenframes.FrameRequest, key string, conv map[string]any) error {
	attached, err := scanQueue(tx, owner, docstore.GroupScan{
		Fields: []string{"state"}, Limit: 1,
		Filters: []docstore.Filter{filter("conversation_id", "==", id), filter("state", "==", string(screenframes.Attached))},
	})
	if err != nil {
		return err
	}
	if len(attached) != 0 {
		return screenframes.ErrConflict
	}
	ref, err := ownerRef(owner, "conversations", id, "photos", row.ID)
	if err != nil {
		return err
	}
	photo, err := load(tx, ref)
	if err != nil {
		return err
	}
	if photo != nil {
		if text(photo, "storage_id") != key {
			return screenframes.ErrConflict
		}
		return nil
	}
	level := text(conv, "data_protection_level")
	if level == "" {
		level = "standard"
	}
	return tx.Create(ref, map[string]any{
		"id": row.ID, "base64": "", "storage_id": key, "content_type": row.ContentType,
		"description": "Just-in-time frame evidence", "discarded": false, "created_at": row.Created,
		"data_protection_level": level,
	})
}

// Photo reads the owner-bound photo's permanent storage reference.
func (s Store) Photo(ctx context.Context, call apix.Call, conversationID, photoID string) (string, string, error) {
	var key, content string
	err := s.read(ctx, call, func(tx *docstore.Tx, owner string) error {
		if _, _, err := conversation(tx, owner, conversationID); err != nil {
			return err
		}
		ref, err := ownerRef(owner, "conversations", conversationID, "photos", photoID)
		if err != nil {
			return err
		}
		row, err := load(tx, ref)
		if err != nil {
			return err
		}
		key, content = text(row, "storage_id"), text(row, "content_type")
		if text(row, "id") != photoID || !screenframes.IsPermanentKey(key) {
			return screenframes.ErrMissing
		}
		switch content {
		case "image/jpeg", "image/png", "image/webp":
		default:
			content = "image/jpeg"
		}
		return nil
	})
	return key, content, err
}
