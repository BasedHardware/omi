package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) readMedia(ctx context.Context, call apix.Call, id string, allowRecording bool, read func(*docstore.Tx, docstore.Ref) error) error {
	owner := call.Tenant()
	return s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		row, _, err := readOwnerRow(tx, owner, id)
		if err != nil {
			return err
		}
		if row.Recording != nil && *row.Recording && !allowRecording {
			return ErrMissing
		}
		if row.Locked {
			return ErrLocked
		}
		ref, err := docstore.Doc("users", owner, "conversations", id)
		if err != nil {
			return ErrMissing
		}
		return read(tx, ref)
	})
}

// Photos reads the named conversation's photo metadata.
func (s *Store) Photos(ctx context.Context, call apix.Call, id string) ([]conversations.Photo, error) {
	var photos []conversations.Photo
	err := s.readMedia(ctx, call, id, false, func(tx *docstore.Tx, parent docstore.Ref) error {
		var err error
		photos, err = readPhotos(tx, parent)
		return err
	})
	return photos, err
}

func readConversationPhotos(tx *docstore.Tx, owner, id string) ([]conversations.Photo, error) {
	ref, err := docstore.Doc("users", owner, "conversations", id)
	if err != nil {
		return nil, err
	}
	return readPhotos(tx, ref)
}

func readPhotos(tx *docstore.Tx, parent docstore.Ref) ([]conversations.Photo, error) {
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: "photos", Limit: 500, Fields: []string{"id", "base64", "storage_id", "content_type",
			"description", "created_at", "discarded", "data_protection_level"},
	})
	if err != nil {
		return nil, err
	}
	if len(rows) == 500 {
		return nil, ErrUnsupported
	}
	photos := make([]conversations.Photo, 0, len(rows))
	for _, row := range rows {
		photo, err := decodePhoto(row.Fields)
		if err != nil {
			return nil, err
		}
		photos = append(photos, photo)
	}
	return photos, nil
}

// Transcripts reads provider diagnostic transcript turns.
func (s *Store) Transcripts(ctx context.Context, call apix.Call, id string) (map[string][]Segment, error) {
	var all map[string][]Segment
	err := s.readMedia(ctx, call, id, false, func(tx *docstore.Tx, parent docstore.Ref) error {
		all = make(map[string][]Segment)
		for _, provider := range []struct{ key, collection string }{
			{"deepgram", "deepgram_streaming"}, {"soniox", "soniox_streaming"},
			{"speechmatics", "speechmatics_streaming"}, {"whisperx", "fal_whisperx"}, {"prerecorded", "prerecorded"},
		} {
			segments, err := readProvider(tx, parent, provider.collection)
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
	err := s.readMedia(ctx, call, id, true, func(*docstore.Tx, docstore.Ref) error { return nil })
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
	err = s.readMedia(ctx, call, id, true, func(*docstore.Tx, docstore.Ref) error { return nil })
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
	err = s.docs.FencedRead(ctx, sharedOwner{owner: owner, canceled: ctx.Err}, owner, func(tx *docstore.Tx) error {
		detail = Detail{}
		row, version, readErr := readOwnerRow(tx, owner, id)
		if readErr != nil {
			return readErr
		}
		visibility := valueOr(row.Visibility, "private")
		if visibility != "public" && visibility != "shared" {
			return conversations.ErrPrivate
		}
		detail, readErr = s.decodeDetail(owner, row, version, true, false)
		return readErr
	})
	switch {
	case errors.Is(err, docstore.ErrOwnerDeleting):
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

func readProvider(tx *docstore.Tx, parent docstore.Ref, collection string) ([]Segment, error) {
	rows, err := tx.ScanChildren(parent, docstore.GroupScan{
		Collection: collection, Limit: 500,
		Fields: []string{"id", "text", "start", "end", "is_user", "speaker", "speaker_id", "person_id", "data_protection_level"},
	})
	if err != nil {
		return nil, err
	}
	if len(rows) == 500 {
		return nil, ErrUnsupported
	}
	segments := make([]Segment, 0, len(rows))
	for _, row := range rows {
		if protection := row.Fields["data_protection_level"]; protection != nil && protection != "standard" {
			return nil, ErrUnsupported
		}
		raw, err := json.Marshal(row.Fields)
		if err != nil {
			return nil, ErrUnsupported
		}
		segment, err := decodeSegment(raw)
		if err != nil {
			return nil, ErrUnsupported
		}
		segment.OriginalText = &segment.Text
		segments = append(segments, segment)
	}
	slices.SortStableFunc(segments, func(a, b Segment) int {
		switch {
		case a.Start < b.Start:
			return -1
		case a.Start > b.Start:
			return 1
		default:
			return 0
		}
	})
	return segments, nil
}
