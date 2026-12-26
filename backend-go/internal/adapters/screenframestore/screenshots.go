package screenframestore

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	settingsField    = "meeting_note_screenshots_enabled"
	sharingField     = "screenshot_sharing_enabled"
	framesCollection = "screen_frames"
	legacyBucket     = "based-hardware-dev-screen-frames"
	frameBound       = 200
)

// Settings reads or changes the owner-level screenshot setting.
func (s Store) Settings(ctx context.Context, call apix.Call, enabled *bool) (bool, error) {
	if enabled != nil {
		err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
			ref, err := ownerRef(owner)
			if err != nil {
				return err
			}
			return tx.Update(ref, map[string]any{settingsField: *enabled})
		})
		if errors.Is(err, docstore.ErrMissing) {
			return false, screenframes.ErrScreenshotState
		}
		return *enabled, err
	}
	var value bool
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		row, err := tenantRow(tx)
		if err != nil {
			return err
		}
		raw, exists := row[settingsField]
		if !exists {
			value = true
			return nil
		}
		var valid bool
		value, valid = screenframes.Toggle(raw)
		if !valid {
			return screenframes.ErrScreenshotState
		}
		return nil
	})
	return value, err
}

func tenantEnabled(tx docstore.TenantReadTx) (bool, error) {
	row, err := tenantRow(tx)
	return boolField(row, settingsField, true), err
}

// ownedConversation also refuses recordings that are not a finished conversation.
func ownedConversation(tx *docstore.Tx, owner, id string) (docstore.Ref, map[string]any, error) {
	ref, row, err := conversation(tx, owner, id)
	if err == nil && unavailableProduct(row) {
		err = screenframes.ErrMissing
	}
	return ref, row, err
}

// SetSharing updates the conversation-level screenshot visibility setting.
func (s Store) SetSharing(ctx context.Context, call apix.Call, id string, enabled bool, client screenframes.Client) error {
	var hidden historyCheck
	if enabled && s.History != nil {
		hidden = s.History(ctx, call, client.Platform, client.Version)
	}
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		ref, row, err := ownedConversation(tx, owner, id)
		if err != nil {
			return err
		}
		if hidden != nil && hidden(tx.TenantRead(ctx), row, s.now()) {
			return screenframes.ErrHistory
		}
		return updateConversation(tx, owner, id, ref, map[string]any{sharingField: enabled})
	})
}

// FrameSet loads approved screenshots after the owner and settings checks.
func (s Store) FrameSet(ctx context.Context, call apix.Call, id, bucket string, client *screenframes.Client) (screenframes.StoredSet, error) {
	var hidden historyCheck
	if client != nil && s.History != nil {
		hidden = s.History(ctx, call, client.Platform, client.Version)
	}
	set, err := s.readFrameSet(ctx, call, call.Tenant(), id, bucket, client != nil, false, hidden)
	if err == nil && client != nil && bucket != "" && s.Approved != nil {
		s.drain(ctx, call, bucket)
	}
	return set, err
}

func (s Store) readFrameSet(ctx context.Context, live docstore.Live, owner, id, bucket string, trusted, shared bool, hidden historyCheck) (screenframes.StoredSet, error) {
	var set screenframes.StoredSet
	err := s.Docs.ReadTenant(ctx, live, func(tx docstore.TenantReadTx) error {
		row, err := tenantConversation(tx, id)
		if err != nil {
			return err
		}
		if shared && !shareable(row, owner, id) {
			return nil
		}
		if shared && !boolField(row, sharingField, true) {
			set.Owner = owner
			return nil
		}
		if hidden != nil && hidden(tx, row, s.now()) {
			return screenframes.ErrHistory
		}
		if shared && (row["capture_time_trust"] == "untrusted" || row["v3_recording_ids"] != nil) {
			if s.SharedCard == nil || !s.SharedCard(tx, owner, row) {
				return nil
			}
		}
		set, err = s.allowedFrameSet(tx, id, row, owner, bucket, trusted, shared)
		return err
	})
	return set, err
}

func (s Store) allowedFrameSet(tx docstore.TenantReadTx, id string, row map[string]any, owner, bucket string, trusted, shared bool) (screenframes.StoredSet, error) {
	allowed := true
	if trusted || shared {
		var err error
		allowed, err = tenantEnabled(tx)
		if err != nil {
			return screenframes.StoredSet{}, err
		}
	}
	set := screenframes.StoredSet{Owner: owner}
	if trusted {
		set.Trusted = s.selection(owner, row)
	}
	if !allowed || bucket == "" {
		return set, nil
	}
	docs, err := scanFrames(tx.ScanChildren, []string{"conversations", id})
	if err != nil {
		return screenframes.StoredSet{}, err
	}
	set.Revision, set.Adjudicated, set.Selection = frameState(row, bucket)
	set.Frames = s.decodeFrames(owner, bucket, docs)
	return set, nil
}

type sharedLive struct {
	owner    string
	canceled func() error
}

func (l sharedLive) Tenant() string { return l.owner }
func (l sharedLive) Err() error     { return l.canceled() }

// SharedSet resolves an unambiguous public owner and applies the same Firestore gate.
func (s Store) SharedSet(ctx context.Context, call apix.Call, id, bucket string) (screenframes.StoredSet, error) {
	if err := call.Err(); err != nil {
		return screenframes.StoredSet{}, err
	}
	rows, err := s.Docs.ScanGroup(ctx, docstore.GroupScan{Collection: "conversations", Limit: 2,
		Filters: []docstore.Filter{filter("id", "==", id)},
		Fields:  []string{"id", "owner_uid", "deleted", "visibility", "recording", "is_locked"}})
	if err != nil || len(rows) != 1 {
		return screenframes.StoredSet{}, err
	}
	owner := sharedOwner(rows[0].Path, id)
	// The index only resolves an owner. Check all sharing fields inside ReadTenant.
	if owner == "" || !shareable(rows[0].Fields, owner, id) {
		return screenframes.StoredSet{}, nil
	}
	set, err := s.readFrameSet(ctx, sharedLive{owner: owner, canceled: ctx.Err}, owner, id, bucket, false, true, nil)
	if errors.Is(err, screenframes.ErrMissing) || errors.Is(err, docstore.ErrOwnerDeleting) {
		return screenframes.StoredSet{}, nil
	}
	if err == nil {
		err = call.Err()
	}
	if err == nil && set.Owner != "" && s.Redis != nil {
		// The derived hint is optional. Discovery always uses the bounded query.
		if cacheErr := s.Redis.SetEX(ctx, "memories-visibility:"+id, owner, 24*time.Hour); cacheErr != nil {
			return set, call.Err()
		}
	}
	return set, err
}

func shareable(row map[string]any, owner, id string) bool {
	visibility := text(row, "visibility")
	storedOwner, exists := row["owner_uid"]
	return text(row, "id") == id && (!exists || storedOwner == owner) &&
		(row["deleted"] == nil || row["deleted"] == false) &&
		(visibility == "shared" || visibility == "public") &&
		(row["recording"] == nil || row["recording"] == false) && (row["is_locked"] == nil || row["is_locked"] == false)
}

func scanFrames[P any](scan func(P, docstore.GroupScan) ([]docstore.ScanRow, error), ref P) ([]docstore.ScanRow, error) {
	rows, err := scan(ref, docstore.GroupScan{Collection: framesCollection, Limit: frameBound + 1,
		Fields: []string{"id", "captured_at", "role", "rank", "caption", "labels", "source_badge", "width", "height",
			"ground", "banner_suitability", "storage_bucket", "data_protection_level"}})
	if err == nil && len(rows) > frameBound {
		return nil, screenframes.ErrConflict
	}
	return rows, err
}

func storageBucket(row docstore.ScanRow) string {
	return cmp.Or(text(row.Fields, "storage_bucket"), legacyBucket)
}

func (s Store) decodeFrames(owner, bucket string, rows []docstore.ScanRow) []screenframes.Frame {
	frames := make([]screenframes.Frame, 0, len(rows))
	for _, row := range rows {
		if storageBucket(row) != bucket || text(row.Fields, "id") != documentID(row) {
			continue
		}
		if frame, ok := s.decodeFrame(owner, row.Fields); ok {
			frames = append(frames, frame)
		}
	}
	return frames
}

func (s Store) decodeFrame(owner string, fields map[string]any) (screenframes.Frame, bool) {
	frame := screenframes.Frame{Role: "strip"}
	raw, err := json.Marshal(fields)
	if err != nil || json.Unmarshal(raw, &frame) != nil {
		return frame, false
	}
	if frame.Role == "" {
		frame.Role = "strip"
	}
	if frame.Labels == nil {
		frame.Labels = []string{}
	}
	if frame.Ground == nil {
		frame.Ground = &screenframes.Ground{Stops: []string{"#5A5D66", "#33363D"}, IsNeutral: true}
	}
	if text(fields, "data_protection_level") == "enhanced" && frame.Caption != "" {
		plain, err := s.Codec.Open(owner, frame.Caption)
		if err != nil {
			return frame, false
		}
		frame.Caption = string(plain)
	}
	return frame, true
}

func frameState(row map[string]any, bucket string) (int64, *time.Time, *string) {
	scoped := row
	prefix := "screen_frames_"
	if bucket != legacyBucket {
		all := field[map[string]any](row, "screen_frames_env_state")
		scoped = field[map[string]any](all, bucketKey(bucket))
		prefix = ""
	}
	var t *time.Time
	var fp *string
	if value := stamp(scoped, prefix+"adjudicated_at"); !value.IsZero() {
		t = &value
	}
	if value, ok := scoped[prefix+"selection_fingerprint"].(string); ok {
		fp = &value
	}
	return integer(scoped, prefix+"revision"), t, fp
}
