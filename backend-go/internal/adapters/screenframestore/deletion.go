package screenframestore

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const cleanupCollection = "screen_frame_cleanup"

func bucketKey(bucket string) string {
	return strings.Map(func(r rune) rune {
		if 'a' <= r && r <= 'z' || 'A' <= r && r <= 'Z' || '0' <= r && r <= '9' || r == '_' {
			return r
		}
		return '_'
	}, bucket)
}

func sharedOwner(path, id string) string {
	parts := strings.Split(path, "/")
	if len(parts) != 4 || parts[0] != "users" || parts[2] != "conversations" || parts[3] != id ||
		!screenframes.Opaque(parts[1]) {
		return ""
	}
	return parts[1]
}

func revisionField(bucket string) string {
	if bucket == legacyBucket {
		return "screen_frames_revision"
	}
	return "screen_frames_env_state." + bucketKey(bucket) + ".revision"
}

// DeleteFrames follows the distinct single-frame and clear-all commit orders.
func (s Store) DeleteFrames(ctx context.Context, c apix.Call, id, frame, bucket string) error {
	var err error
	if frame == "" {
		err = s.clear(ctx, c, id, bucket)
	} else {
		err = s.removeOne(ctx, c, id, frame, bucket)
	}
	if err != nil || bucket == "" {
		return err
	}
	return s.write(ctx, c, func(tx *docstore.Tx, owner string) error {
		ref, row, readErr := conversation(tx, owner, id)
		if readErr != nil {
			return readErr
		}
		rev, _, _ := frameState(row, bucket)
		if updateErr := updateConversation(tx, owner, id, ref, map[string]any{revisionField(bucket): rev + 1}); updateErr != nil {
			return updateErr
		}
		return tx.RotateBatchPrivacyToken(owner)
	})
}

func (s Store) removeOne(ctx context.Context, c apix.Call, id, frame, bucket string) error {
	var exists bool
	err := s.write(ctx, c, func(tx *docstore.Tx, owner string) error {
		if _, _, e := ownedConversation(tx, owner, id); e != nil {
			return e
		}
		ref, e := ownerRef(owner, "conversations", id, framesCollection, frame)
		if e != nil {
			return e
		}
		var row map[string]any
		exists, e = tx.Get(ref, &row)
		if e != nil || !exists {
			return e
		}
		if storageBucket(docstore.ScanRow{Fields: row}) != bucket {
			return screenframes.ErrFrameMissing
		}
		if s.Approved == nil {
			return screenframes.ErrScreenshotState
		}
		return tx.Delete(ref)
	})
	if err != nil {
		return err
	}
	// Python evicts both variants even when no metadata remains.
	if s.Approved == nil || s.Approved.erase(ctx, bucket, c.Tenant(), id, frame) != nil {
		return screenframes.ErrScreenshotState
	}
	if !exists {
		return screenframes.ErrFrameMissing
	}
	rows, err := s.frameRows(ctx, c, id)
	if err != nil {
		return err
	}
	rows = slices.DeleteFunc(rows, func(row docstore.ScanRow) bool { return storageBucket(row) != bucket })
	if len(rows) == 0 {
		return nil
	}
	return s.promote(ctx, c, id, rows)
}

func (s Store) frameRows(ctx context.Context, c apix.Call, id string) ([]docstore.ScanRow, error) {
	var rows []docstore.ScanRow
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		if _, e := tenantConversation(tx, id); e != nil {
			return e
		}
		var e error
		rows, e = tx.ScanChildren([]string{"conversations", id}, docstore.GroupScan{Collection: framesCollection, Limit: frameBound + 1, Fields: []string{"id", "storage_bucket", "role", "rank", "banner_suitability", "captured_at", "caption", "screen_summary", "visible_participant_names", "data_protection_level"}})
		return e
	})
	if err != nil {
		return nil, err
	}
	if len(rows) > frameBound {
		return nil, screenframes.ErrConflict
	}
	for _, r := range rows {
		if documentID(r) != text(r.Fields, "id") || !screenframes.Opaque(documentID(r)) {
			return nil, screenframes.ErrConflict
		}
	}
	return rows, nil
}

func (s Store) clear(ctx context.Context, c apix.Call, id, bucket string) error {
	rows, err := s.frameRows(ctx, c, id)
	if err != nil || len(rows) == 0 {
		return err
	}
	if s.Approved == nil {
		return screenframes.ErrConflict
	}
	for _, r := range rows {
		target, frame := storageBucket(r), documentID(r)
		if err = c.Err(); err != nil {
			return err
		}
		if err = s.Approved.erase(ctx, target, c.Tenant(), id, frame); err != nil {
			if target == bucket {
				return screenframes.ErrScreenshotState
			}
			if err = s.deferRemoval(ctx, c, target, id, frame); err != nil {
				return err
			}
		}
	}
	return s.write(ctx, c, func(tx *docstore.Tx, owner string) error {
		return removeDocuments(tx, owner, id, rows)
	})
}

func removeDocuments(tx *docstore.Tx, owner, id string, rows []docstore.ScanRow) error {
	refs := make([]docstore.Ref, 0, len(rows))
	for _, r := range rows {
		ref, e := ownerRef(owner, "conversations", id, framesCollection, documentID(r))
		if e != nil {
			return e
		}
		var doc map[string]any
		version, e := tx.GetVersion(ref, &doc)
		if e != nil {
			return e
		}
		if !version.Equal(r.UpdateTime) {
			return screenframes.ErrConflict
		}
		refs = append(refs, ref)
	}
	for _, ref := range refs {
		if e := tx.Delete(ref); e != nil {
			return e
		}
	}
	return nil
}

func (s Store) deferRemoval(ctx context.Context, c apix.Call, bucket, id, frame string) error {
	ref, err := docstore.Doc(cleanupCollection, bucketKey(bucket)+"__"+frame)
	if err != nil {
		return err
	}
	full, thumb := paths(c.Tenant(), id, frame)
	return s.write(ctx, c, func(tx *docstore.Tx, owner string) error {
		var current map[string]any
		exists, e := tx.Get(ref, &current)
		if e != nil {
			return e
		}
		if exists && (text(current, "uid") != owner || text(current, "conversation_id") != id || text(current, "bucket") != bucket) {
			return screenframes.ErrConflict
		}
		return tx.Set(ref, map[string]any{"bucket": bucket, "uid": owner, "conversation_id": id, "frame_id": frame, "created_at": s.now(), "object_paths": []string{full, thumb}})
	})
}

func (s Store) promote(ctx context.Context, c apix.Call, id string, rows []docstore.ScanRow) error {
	slices.SortStableFunc(rows, func(a, b docstore.ScanRow) int {
		return stamp(a.Fields, "captured_at").Compare(stamp(b.Fields, "captured_at"))
	})
	banner, best := "", 0.35
	var level string
	for _, r := range rows {
		if score := number(r.Fields["banner_suitability"]); score >= best {
			banner, best = documentID(r), score
		}
		if level == "" && r.Fields["data_protection_level"] == nil {
			level = s.protection(ctx, c)
		}
	}
	return s.write(ctx, c, func(tx *docstore.Tx, owner string) error {
		return s.persistSurvivors(tx, owner, id, rows, banner, level)
	})
}

func (s Store) persistSurvivors(tx *docstore.Tx, owner, id string, rows []docstore.ScanRow, banner, level string) error {
	parent, _, err := conversation(tx, owner, id)
	if err != nil {
		return err
	}
	rank := 0
	for _, r := range rows {
		ref, e := ownerRef(owner, "conversations", id, framesCollection, documentID(r))
		if e != nil {
			return e
		}
		fields := map[string]any{"role": "strip", "rank": min(rank, screenframes.StripLimit)}
		if documentID(r) == banner {
			fields["role"], fields["rank"] = "banner", 0
		} else {
			rank++
		}
		if r.Fields["data_protection_level"] == nil {
			if e = s.backfill(owner, r.Fields, fields, level); e != nil {
				return e
			}
		}
		if e = tx.UpdateAtVersion(ref, fields, r.UpdateTime); e != nil {
			return e
		}
	}
	return tx.Update(parent, map[string]any{"has_content": true})
}

func (s Store) protection(ctx context.Context, c apix.Call) string {
	key := "user:" + c.Tenant() + ":data_protection_level"
	if level, ok, err := s.Redis.Get(ctx, key); err == nil && ok && level != "" {
		return level
	}
	var profile map[string]any
	if _, err := s.Docs.ReadTenantRoot(ctx, c, []string{"data_protection_level"}, &profile); err != nil {
		return "enhanced"
	}
	level := text(profile, "data_protection_level")
	if level == "" {
		level = "enhanced"
	}
	if _, err := s.Redis.Do(ctx, "SET", key, level); err != nil {
		return "enhanced"
	}
	return level
}

func (s Store) backfill(owner string, old, fields map[string]any, level string) error {
	fields["data_protection_level"] = level
	if level != "enhanced" {
		return nil
	}
	for _, key := range []string{"caption", "screen_summary"} {
		if value, ok := old[key].(string); ok {
			sealed, err := s.Codec.Seal(owner, []byte(value))
			if err != nil {
				return err
			}
			fields[key] = sealed
		}
	}
	if names, ok := old["visible_participant_names"].([]any); ok {
		updated := slices.Clone(names)
		for i, name := range names {
			if value, valid := name.(string); valid {
				sealed, err := s.Codec.Seal(owner, []byte(value))
				if err != nil {
					return err
				}
				updated[i] = sealed
			}
		}
		fields["visible_participant_names"] = updated
	}
	return nil
}
