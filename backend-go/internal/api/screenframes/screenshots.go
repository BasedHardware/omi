package screenframes

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type setting struct {
	Enabled bool `json:"meeting_note_screenshots_enabled"`
}

type screenshotRequest struct {
	conversation, frame string
}

type sharingRequest struct {
	conversation string
	enabled      bool
}

type signedFrame struct {
	Frame
	Focal     any       `json:"focal_region"`
	Content   string    `json:"content_url"`
	Thumbnail string    `json:"thumbnail_url"`
	Expires   time.Time `json:"url_expires_at"`
}

type frameSet struct {
	Revision    int64         `json:"revision"`
	Banner      *signedFrame  `json:"banner"`
	Strip       []signedFrame `json:"strip"`
	Adjudicated *time.Time    `json:"adjudicated_at"`
	Selection   *string       `json:"selection_fingerprint"`
	Trusted     *string       `json:"trusted_selection_fingerprint"`
}

func decodeSettings(in apix.Input) (bool, *apix.Error) {
	req, err := decodeJSON[struct {
		Enabled *bool `json:"meeting_note_screenshots_enabled"`
	}](in, true)
	if err != nil {
		return false, err
	}
	if req.Enabled == nil {
		return false, issue("body", "meeting_note_screenshots_enabled", "missing", "Field required")
	}
	return *req.Enabled, nil
}

func decodeSharing(in apix.Input) (sharingRequest, *apix.Error) {
	id, err := conversationID(in)
	if err != nil {
		return sharingRequest{}, err
	}
	req, err := decodeJSON[struct {
		Enabled *bool `json:"enabled"`
	}](in, true)
	if err != nil {
		return sharingRequest{}, err
	}
	if req.Enabled == nil {
		return sharingRequest{}, issue("body", "enabled", "missing", "Field required")
	}
	return sharingRequest{id, *req.Enabled}, nil
}

func decodeDelete(in apix.Input) (screenshotRequest, *apix.Error) {
	id, err := conversationID(in)
	if err != nil || in.Path("frame_id") == "" {
		return screenshotRequest{conversation: id}, err
	}
	frame, err := pathID(in, "frame_id")
	return screenshotRequest{conversation: id, frame: frame}, err
}

func (s service) settings(ctx context.Context, call apix.Call, _ struct{}) (setting, error) {
	enabled, err := s.Screenshots.Settings(ctx, call, nil)
	return setting{enabled}, screenshotError(err)
}

func (s service) setSettings(ctx context.Context, call apix.Call, enabled bool) (setting, error) {
	value, err := s.Screenshots.Settings(ctx, call, &enabled)
	return setting{value}, screenshotError(err)
}

func (s service) screenshots(ctx context.Context, call apix.Call, id string) (frameSet, error) {
	set, err := s.Screenshots.FrameSet(ctx, call, id, s.Bucket, true)
	if err != nil {
		return frameSet{}, screenshotError(err)
	}
	return s.signSet(ctx, call, id, set)
}

func (s service) shared(ctx context.Context, call apix.Call, id string) (frameSet, error) {
	set, err := s.Screenshots.SharedSet(ctx, call, id, s.Bucket)
	if err != nil {
		return frameSet{}, refusal(503, reasonUnavailable, "Shared conversation unavailable")
	}
	return s.signSet(ctx, call, id, set)
}

func (s service) share(ctx context.Context, call apix.Call, req sharingRequest) (frameSet, error) {
	if err := s.Screenshots.SetSharing(ctx, call, req.conversation, req.enabled); err != nil {
		return frameSet{}, screenshotError(err)
	}
	set, err := s.Screenshots.FrameSet(ctx, call, req.conversation, s.Bucket, false)
	if err != nil {
		return frameSet{}, screenshotError(err)
	}
	return s.signSet(ctx, call, req.conversation, set)
}

func (s service) deleteFrames(ctx context.Context, call apix.Call, req screenshotRequest) (frameSet, error) {
	removed, set, err := s.Screenshots.DeleteFrames(ctx, call, req.conversation, req.frame, s.Bucket)
	if err != nil {
		if errors.Is(err, ErrFrameMissing) {
			return frameSet{}, refusal(404, reasonMissing, "Screenshot not found")
		}
		return frameSet{}, screenshotError(err)
	}
	for _, object := range removed {
		if s.Objects == nil {
			return frameSet{}, refusal(503, reasonUnavailable, "Frame object store unavailable")
		}
		if err := s.Objects.Delete(ctx, call, object); err != nil {
			return frameSet{}, unavailable(err)
		}
		if err := s.Screenshots.CompleteFrameDeletion(ctx, call, s.Bucket, object); err != nil {
			return frameSet{}, unavailable(err)
		}
	}
	return s.signSet(ctx, call, req.conversation, set)
}

func (s service) signSet(ctx context.Context, call apix.Call, id string, set StoredSet) (frameSet, error) {
	out := frameSet{Revision: set.Revision, Strip: []signedFrame{}, Adjudicated: set.Adjudicated, Selection: set.Selection, Trusted: set.Trusted}
	if len(set.Frames) != 0 && s.Objects == nil {
		return frameSet{}, refusal(503, reasonUnavailable, "Frame object store unavailable")
	}
	for _, frame := range set.Frames {
		if !frameValid(frame) {
			continue
		}
		if frame.Role == "strip" && len(out.Strip) == StripLimit {
			continue
		}
		urls, err := s.Objects.Sign(ctx, call, Object{Owner: set.Owner, Conversation: id, Key: frame.ID})
		if err != nil {
			return frameSet{}, unavailable(err)
		}
		pair := signedFrame{Frame: frame, Content: urls.Content, Thumbnail: urls.Thumbnail, Expires: urls.ContentExpires}
		if urls.ThumbnailExpires.Before(pair.Expires) {
			pair.Expires = urls.ThumbnailExpires
		}
		if frame.Role == "banner" {
			out.Banner = &pair
		} else {
			out.Strip = append(out.Strip, pair)
		}
	}
	return out, nil
}

func frameValid(f Frame) bool {
	badges := []string{"code", "browser", "document", "slides", "product"}
	return Opaque(f.ID) && !f.Captured.IsZero() && (f.Role == "strip" || f.Role == "banner") &&
		f.Rank >= 0 && f.Rank <= StripLimit && textLength(f.Caption, 0, 160) &&
		len(f.Labels) <= 8 && (f.Badge == nil || slices.Contains(badges, *f.Badge)) &&
		f.Ground != nil && len(f.Ground.Stops) == 2
}

func screenshotError(err error) error {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, ErrMissing):
		return refusal(404, reasonMissing, "Conversation not found")
	default:
		return unavailable(err)
	}
}

// IsPermanentKey checks the namespace used by the approved photo image reader.
func IsPermanentKey(key string) bool {
	return Opaque(key) && strings.HasPrefix(key, PermanentPrefix) && len(key) > len(PermanentPrefix)
}
