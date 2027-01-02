package screenframestore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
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

type deletion struct {
	owner, conversation, frame, bucket string
	now                                time.Time
}

// DeleteFrames retires screenshot metadata, advances the revision and durably stages object deletion.
func (s Store) DeleteFrames(ctx context.Context, call apix.Call, id, frame, bucket string) ([]screenframes.Object, screenframes.StoredSet, error) {
	req := deletion{owner: call.Tenant(), conversation: id, frame: frame, bucket: bucket, now: s.now()}
	var objects []screenframes.Object
	var set screenframes.StoredSet
	err := s.write(ctx, call, func(tx *docstore.Tx, _ string) error {
		var err error
		objects, set, err = s.deleteFrames(tx, req)
		return err
	})
	return objects, set, err
}

func (s Store) deleteFrames(tx *docstore.Tx, req deletion) ([]screenframes.Object, screenframes.StoredSet, error) {
	ref, row, err := conversation(tx, req.owner, req.conversation)
	if err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	enabled, err := enabledForOwner(tx, req.owner)
	if err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	docs, err := scanFrames(tx.ScanChildren, ref)
	if err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	// With no configured bucket, Python still deletes frame metadata and stages
	// cleanup under each row's storage bucket without bumping a bucket-scoped revision.
	if req.bucket == "" {
		if req.frame != "" {
			return nil, screenframes.StoredSet{}, screenframes.ErrFrameMissing
		}
		if len(docs) == 0 {
			return nil, screenframes.StoredSet{}, nil
		}
		objects, stageErr := req.stageDeletions(tx, docs)
		return objects, screenframes.StoredSet{}, stageErr
	}
	removed, survivors := req.partition(docs)
	if req.frame != "" && len(removed) == 0 {
		return nil, screenframes.StoredSet{}, screenframes.ErrFrameMissing
	}
	objects, err := req.stageDeletions(tx, removed)
	if err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	if err := req.rank(tx, survivors); err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	rev, adjudicated, selection := frameState(row, req.bucket)
	if err := updateConversation(tx, req.owner, req.conversation, ref, map[string]any{revisionField(req.bucket): rev + 1}); err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	// Python bumps the revision with a merge that rotates the batch privacy
	// memo. Preserve the memo invalidation with the owner-fenced update.
	if err := tx.RotateBatchPrivacyToken(req.owner); err != nil {
		return nil, screenframes.StoredSet{}, err
	}
	// A withdrawn conversation shows none of the pictures that remain.
	if !enabled && req.frame != "" || playback.Withdrawn(row) {
		return objects, screenframes.StoredSet{}, nil
	}
	return objects, screenframes.StoredSet{Owner: req.owner, Revision: rev + 1,
		Frames: s.decodeFrames(req.owner, req.bucket, survivors), Adjudicated: adjudicated, Selection: selection}, nil
}

func (d deletion) partition(rows []docstore.ScanRow) (removed, survivors []docstore.ScanRow) {
	for _, row := range rows {
		if d.frame == "" || (d.frame == documentID(row) && storageBucket(row) == d.bucket) {
			removed = append(removed, row)
		} else if storageBucket(row) == d.bucket {
			survivors = append(survivors, row)
		}
	}
	return removed, survivors
}

func revisionField(bucket string) string {
	if bucket == legacyBucket {
		return "screen_frames_revision"
	}
	return "screen_frames_env_state." + bucketKey(bucket) + ".revision"
}

func cleanupRef(bucket string, object screenframes.Object) (docstore.Ref, error) {
	return docstore.Doc(cleanupCollection, digest(strings.Join([]string{bucket, object.Owner, object.Conversation, object.Key}, "\x00")))
}

func (d deletion) stageDeletions(tx *docstore.Tx, rows []docstore.ScanRow) ([]screenframes.Object, error) {
	objects := make([]screenframes.Object, 0, len(rows))
	for _, row := range rows {
		id, bucket := documentID(row), storageBucket(row)
		if !screenframes.Opaque(id) {
			return nil, screenframes.ErrConflict
		}
		object := screenframes.Object{Owner: d.owner, Conversation: d.conversation, Key: id}
		if err := d.stageDelete(tx, bucket, object); err != nil {
			return nil, err
		}
		if bucket == d.bucket {
			objects = append(objects, object)
		}
	}
	return objects, nil
}

func (d deletion) stageDelete(tx *docstore.Tx, bucket string, object screenframes.Object) error {
	debt, err := cleanupRef(bucket, object)
	if err != nil {
		return err
	}
	stem := object.Owner + "/" + object.Conversation + "/" + object.Key
	if writeErr := tx.Set(debt, map[string]any{
		"bucket": bucket, "uid": object.Owner, "conversation_id": object.Conversation, "frame_id": object.Key,
		"object_paths": []string{stem + ".jpg", stem + "_thumb.jpg"}, "created_at": d.now,
	}); writeErr != nil {
		return writeErr
	}
	ref, err := ownerRef(object.Owner, "conversations", object.Conversation, framesCollection, object.Key)
	if err != nil {
		return err
	}
	return tx.Delete(ref)
}

// CompleteFrameDeletion removes a receipt after both object variants are gone.
func (s Store) CompleteFrameDeletion(ctx context.Context, call apix.Call, bucket string, object screenframes.Object) error {
	return s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		if owner != object.Owner {
			return screenframes.ErrDevice
		}
		ref, err := cleanupRef(bucket, object)
		if err != nil {
			return err
		}
		return tx.Delete(ref)
	})
}

func (d deletion) rank(tx *docstore.Tx, survivors []docstore.ScanRow) error {
	slices.SortStableFunc(survivors, func(a, b docstore.ScanRow) int {
		return stamp(a.Fields, "captured_at").Compare(stamp(b.Fields, "captured_at"))
	})
	banner, best := "", 0.35
	for _, row := range survivors {
		if score := number(row.Fields["banner_suitability"]); score >= best {
			banner, best = documentID(row), score
		}
	}
	rank := 0
	for _, row := range survivors {
		id := documentID(row)
		role, index := "strip", min(rank, screenframes.StripLimit)
		if id == banner {
			role, index = "banner", 0
		} else {
			rank++
		}
		ref, err := ownerRef(d.owner, "conversations", d.conversation, framesCollection, id)
		if err != nil {
			return err
		}
		if err := tx.Update(ref, map[string]any{"role": role, "rank": index}); err != nil {
			return err
		}
		row.Fields["role"], row.Fields["rank"] = role, index
	}
	return nil
}
