package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) readMedia(ctx context.Context, call apix.Call, q conversations.DetailRead, allowRecording bool, read func(docstore.TenantReadTx, []string) error) error {
	if !docstore.StorableID(q.ID) {
		return ErrMissing
	}
	var history *historyRule
	if !allowRecording && s.list != nil {
		history = s.freeHistory(ctx, call, q)
	}
	owner := call.Tenant()
	return s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		path := []string{"conversations", q.ID}
		if err := s.checkMediaAccess(ctx, tx, owner, q.ID, path, allowRecording, history); err != nil {
			return err
		}
		return read(tx, path)
	})
}

func (s *Store) checkMediaAccess(ctx context.Context, tx docstore.TenantReadTx, owner, id string, path []string, allowRecording bool, history *historyRule) error {
	var row map[string]any
	exists, err := tx.Get(path, &row)
	if err != nil {
		return err
	}
	if !exists || row["id"] != id || truthy(row["deleted"]) || truthy(row["sync_merged_into"]) || !allowRecording && truthy(row["recording"]) {
		return ErrMissing
	}
	if gone, err := hasTombstone(tx, id); err != nil {
		return err
	} else if gone {
		return ErrMissing
	}
	if allowed, err := disclosure.New(tx, owner).PairingAllows(row); err != nil {
		return ErrUnsupported
	} else if !allowed {
		return ErrMissing
	}
	if allowRecording {
		if err := s.checkRecordingAccess(ctx, tx, owner, row); err != nil {
			return err
		}
	}
	if truthy(row["is_locked"]) {
		return ErrLocked
	}
	if history != nil && hiddenHistory(tx, history, row, s.list.clk.Now()) {
		return conversations.ErrHistory
	}
	return nil
}

// Photos reads the named conversation's photo metadata.
func (s *Store) Photos(ctx context.Context, call apix.Call, q conversations.DetailRead) ([]json.RawMessage, error) {
	var photos []json.RawMessage
	err := s.readMedia(ctx, call, q, false, func(tx docstore.TenantReadTx, parent []string) error {
		var err error
		photos, err = s.mediaChildren(tx, parent, "photos")
		return err
	})
	return photos, err
}

func readPhotos(tx docstore.TenantReadTx, parent []string, limit int, allowed func(time.Time) bool) ([]conversations.Photo, error) {
	if limit <= 0 {
		return nil, readmodel.ErrBudgetExhausted
	}
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: "photos", Limit: limit, Fields: []string{"id", "base64", "storage_id", "content_type",
			"description", "created_at", "discarded", "data_protection_level"},
	})
	if err != nil {
		return nil, err
	}
	if len(rows) == 500 {
		return nil, ErrUnsupported
	}
	if len(rows) == limit {
		return nil, readmodel.ErrBudgetExhausted
	}
	photos := make([]conversations.Photo, 0, len(rows))
	for _, row := range rows {
		if allowed != nil {
			if at, ok := row.Fields["created_at"].(time.Time); !ok || !allowed(at) {
				continue
			}
		}
		photo, err := decodePhoto(row.Fields)
		if err != nil {
			return nil, err
		}
		photos = append(photos, photo)
	}
	return photos, nil
}

// Transcripts reads provider diagnostic transcript turns.
func (s *Store) Transcripts(ctx context.Context, call apix.Call, q conversations.DetailRead) (map[string][]json.RawMessage, error) {
	var all map[string][]json.RawMessage
	err := s.readMedia(ctx, call, q, false, func(tx docstore.TenantReadTx, parent []string) error {
		all = make(map[string][]json.RawMessage)
		for _, provider := range []struct{ key, collection string }{
			{"deepgram", "deepgram_streaming"}, {"soniox", "soniox_streaming"},
			{"speechmatics", "speechmatics_streaming"}, {"whisperx", "fal_whisperx"}, {"prerecorded", "prerecorded"},
		} {
			segments, err := s.mediaChildren(tx, parent, provider.collection)
			if err != nil {
				return err
			}
			all[provider.key] = segments
		}
		return nil
	})
	return all, err
}

// Recording reports presence of the owner-scoped recording object.
func (s *Store) Recording(ctx context.Context, call apix.Call, id string) (bool, error) {
	err := s.readMedia(ctx, call, conversations.DetailRead{ID: id}, true, func(docstore.TenantReadTx, []string) error { return nil })
	if err != nil {
		return false, err
	}
	if s.recordings == nil {
		return false, ErrUnsupported
	}
	exists, err := s.recordings.Exists(ctx, call.Tenant(), id)
	if err != nil || !exists {
		return false, err
	}
	err = s.readMedia(ctx, call, conversations.DetailRead{ID: id}, true, func(docstore.TenantReadTx, []string) error { return nil })
	return err == nil, err
}

// sharedOwner binds the anonymous request lifetime to the candidate owner
// obtained from the share index. The only consumer checks the named
// conversation's current visibility before returning content.
type sharedOwner struct {
	owner    string
	canceled func() error
}

func (s sharedOwner) Tenant() string { return s.owner }
func (s sharedOwner) Err() error     { return s.canceled() }

// Shared rechecks a share candidate against the fenced owner row.
func (s *Store) Shared(ctx context.Context, call apix.Call, id string) (Detail, error) {
	if err := call.Err(); err != nil {
		return Detail{}, err
	}
	if call.Principal().Class != apix.AuthNone {
		return Detail{}, conversations.ErrPrivate
	}
	if _, err := docstore.Doc("users", "_", "conversations", id); err != nil {
		return Detail{}, conversations.ErrPrivate
	}
	if s.shares == nil {
		return Detail{}, ErrUnsupported
	}
	owner, found, err := s.shares.Get(ctx, "memories-visibility:"+id)
	if err != nil {
		return Detail{}, ErrUnsupported
	}
	if !found {
		return Detail{}, conversations.ErrPrivate
	}
	var detail Detail
	err = s.docs.ReadTenant(ctx, sharedOwner{owner: owner, canceled: ctx.Err}, func(tx docstore.TenantReadTx) error {
		var readErr error
		detail, readErr = s.sharedDetail(ctx, tx, owner, id)
		return readErr
	})
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting), errors.Is(err, ErrMissing):
		// Someone else's link never tells a note that is gone from one that was never shared.
		return Detail{}, conversations.ErrPrivate
	case errors.Is(err, crypt.ErrUnreadable):
		return Detail{}, ErrUnsupported
	case err != nil:
		return Detail{}, err
	default:
		if err := call.Err(); err != nil {
			return Detail{}, err
		}
		return detail, nil
	}
}

func decodePhoto(fields map[string]any) (conversations.Photo, error) {
	raw, err := json.Marshal(fields)
	if err != nil {
		return conversations.Photo{}, ErrUnsupported
	}
	var photo conversations.Photo
	if err := json.Unmarshal(raw, &photo); err != nil || photo.CreatedAt.IsZero() ||
		photo.Protection != nil && *photo.Protection != "standard" {
		return conversations.Photo{}, ErrUnsupported
	}
	if photo.StorageID != nil {
		id := strings.TrimSpace(*photo.StorageID)
		if id == "" || strings.ContainsAny(id, "/\\") || strings.HasPrefix(id, "http:") || strings.HasPrefix(id, "https:") {
			return conversations.Photo{}, ErrUnsupported
		}
		photo.StorageID = &id
	}
	if photo.ContentType != nil {
		mediaType := strings.ToLower(strings.TrimSpace(*photo.ContentType))
		if !strings.HasPrefix(mediaType, "image/") || len(mediaType) > 100 {
			return conversations.Photo{}, ErrUnsupported
		}
		photo.ContentType = &mediaType
	}
	return photo, nil
}

func (s *Store) mediaChildren(tx docstore.TenantReadTx, parent []string, collection string) ([]json.RawMessage, error) {
	photos := collection == "photos"
	scan := docstore.GroupScan{Collection: collection, Limit: 500, FullDocument: true}
	var rows []map[string]any
	for {
		page, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, err
		}
		for _, child := range page {
			if err := s.prepareMediaChild(child.Fields, photos); err != nil {
				return nil, err
			}
			rows = append(rows, child.Fields)
		}
		if len(page) < scan.Limit {
			break
		}
		scan.AfterPath = page[len(page)-1].Path
	}
	out, err := convwire.EncodeMedia(rows, photos)
	if errors.Is(err, convwire.ErrInvalid) {
		return nil, conversations.ErrPythonRaises
	}
	if err != nil {
		return nil, ErrUnsupported
	}
	return out, nil
}

func (s *Store) prepareMediaChild(fields map[string]any, photos bool) error {
	if protection := fields["data_protection_level"]; protection != nil && protection != "standard" {
		return ErrUnsupported
	}
	if photos {
		if _, ok := fields["created_at"]; !ok {
			if s.list == nil {
				return ErrUnsupported
			}
			fields["created_at"] = s.list.clk.Now().UTC().Truncate(time.Microsecond)
		}
		return nil
	}
	fields["original_text"] = fields["text"]
	if !truthy(fields["id"]) {
		fields["id"] = uuid.NewString()
	}
	return nil
}

func (s *Store) checkRecordingAccess(ctx context.Context, tx docstore.TenantReadTx, owner string, row readmodel.Row) error {
	if disclosure.Mixed(row) {
		partCtx, cancel, budget := s.viewContext(ctx)
		defer cancel()
		var spent error
		parts := s.parts(partCtx, tx, mcpValue[string](row["id"]), &budget.Budget, &spent)
		decoded := storedcodec.Transcript(s.codec, owner, row, parts)
		if spent != nil {
			return errors.Join(disclosure.ErrUnread, spent)
		}
		if decoded.Outcome != "ok" {
			return ErrMissing
		}
		row["transcript_segments"] = decoded.Segments
		_, reduced, err := disclosure.New(speechReader{tx, budget, pageMarkers{}}, owner).WithClaimedSources().Project(row)
		if errors.Is(err, disclosure.ErrHidden) || err == nil && reduced {
			return ErrMissing
		}
		if err != nil {
			return err
		}
	}
	if visible, err := disclosure.WholeRecording(row, tx.DeletedConversations); err != nil {
		return err
	} else if !visible {
		return ErrMissing
	}
	return nil
}
