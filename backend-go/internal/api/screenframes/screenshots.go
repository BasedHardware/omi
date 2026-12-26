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

// Client identifies the reading app for the free history rule.
type Client struct{ Platform, Version string }

type sharingRequest struct {
	client       Client
	conversation string
	enabled      bool
}

type signedFrame struct {
	Frame
	Focal      any    `json:"focal_region"`
	Content    string `json:"content_url"`
	Thumbnail  string `json:"thumbnail_url"`
	CapturedAt string `json:"captured_at"`
	Expires    string `json:"url_expires_at"`
}

type frameSet struct {
	Revision    int64         `json:"revision"`
	Banner      *signedFrame  `json:"banner"`
	Strip       []signedFrame `json:"strip"`
	Adjudicated *string       `json:"adjudicated_at"`
	Selection   *string       `json:"selection_fingerprint"`
	Trusted     *string       `json:"trusted_selection_fingerprint"`
}

func decodeSettings(in apix.Input) (bool, *apix.Error) {
	return decodeSwitch(in, "meeting_note_screenshots_enabled")
}

func decodeRead(in apix.Input) (sharingRequest, *apix.Error) {
	id, err := conversationID(in)
	return sharingRequest{conversation: id, client: Client{in.Header("X-App-Platform"), in.Header("X-App-Version")}}, err
}

func decodeSharing(in apix.Input) (sharingRequest, *apix.Error) {
	req, err := decodeRead(in)
	if err == nil {
		req.enabled, err = decodeSwitch(in, "enabled")
	}
	return req, err
}

func decodeSwitch(in apix.Input, name string) (bool, *apix.Error) {
	if len(in.Body) == 0 || strings.TrimSpace(string(in.Body)) == "null" {
		return false, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	body, err := decodeJSON[any](in, false)
	if err != nil {
		return false, err
	}
	fields, ok := body.(map[string]any)
	if !ok {
		return false, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: body})
	}
	raw, exists := fields[name]
	enabled, valid := Toggle(raw)
	var issues []apix.Issue
	loc := []any{"body", name}
	if !exists {
		issues = append(issues, apix.Issue{Type: "missing", Loc: loc, Msg: "Field required", Input: fields})
	} else if !valid {
		issue := apix.Issue{Type: "bool_type", Loc: loc, Msg: "Input should be a valid boolean", Input: raw}
		switch raw.(type) {
		case string, float64:
			issue.Type = "bool_parsing"
			issue.Msg += ", unable to interpret input"
		}
		issues = append(issues, issue)
	}
	for field, value := range fields {
		if field != name {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", field}, Msg: "Extra inputs are not permitted", Input: value})
		}
	}
	if len(issues) > 0 {
		return false, apix.Invalid(issues...)
	}
	return enabled, nil
}

// Toggle accepts the non-strict booleans used by both Pydantic settings models.
func Toggle(raw any) (bool, bool) {
	if s, ok := raw.(string); ok {
		raw = strings.ToLower(s)
	}
	switch raw {
	case true, 1.0, int64(1), "1", "true", "t", "on", "yes", "y":
		return true, true
	case false, 0.0, int64(0), "0", "false", "f", "off", "no", "n":
		return false, true
	}
	return false, false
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

func (s service) screenshots(ctx context.Context, call apix.Call, req sharingRequest) (frameSet, error) {
	id := req.conversation
	set, err := s.Screenshots.FrameSet(ctx, call, id, s.Bucket, &req.client)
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
	if err := s.Screenshots.SetSharing(ctx, call, req.conversation, req.enabled, req.client); err != nil {
		return frameSet{}, screenshotError(err)
	}
	set, err := s.Screenshots.FrameSet(ctx, call, req.conversation, s.Bucket, nil)
	if err != nil {
		return frameSet{}, screenshotError(err)
	}
	return s.signSet(ctx, call, req.conversation, set)
}

func (s service) deleteFrames(ctx context.Context, call apix.Call, req screenshotRequest) (frameSet, error) {
	err := s.Screenshots.DeleteFrames(ctx, call, req.conversation, req.frame, s.Bucket)
	if err != nil {
		if errors.Is(err, ErrFrameMissing) {
			return frameSet{}, refusal(404, reasonMissing, "Screenshot not found")
		}
		return frameSet{}, screenshotError(err)
	}
	set, err := s.Screenshots.FrameSet(ctx, call, req.conversation, s.Bucket, nil)
	if err != nil {
		return frameSet{}, screenshotError(err)
	}
	out, err := s.signSet(ctx, call, req.conversation, set)
	if err != nil || req.frame == "" {
		return out, err
	}
	enabled, err := s.Screenshots.Settings(ctx, call, nil)
	if err != nil {
		return frameSet{}, screenshotError(err)
	}
	if !enabled {
		return frameSet{Strip: []signedFrame{}}, nil
	}
	return out, nil
}

func wireTime(t time.Time) string {
	if t.Nanosecond()/1000 == 0 {
		return t.UTC().Truncate(time.Second).Format(time.RFC3339)
	}
	return t.UTC().Format("2006-01-02T15:04:05.000000Z")
}

func (s service) signSet(ctx context.Context, call apix.Call, id string, set StoredSet) (frameSet, error) {
	out := frameSet{Revision: set.Revision, Strip: []signedFrame{}, Selection: set.Selection, Trusted: set.Trusted}
	if set.Adjudicated != nil {
		stamp := wireTime(*set.Adjudicated)
		out.Adjudicated = &stamp
	}
	if len(set.Frames) != 0 && s.signer == nil {
		return frameSet{}, refusal(503, reasonUnavailable, "Frame object store unavailable")
	}
	for _, frame := range set.Frames {
		if !Opaque(frame.ID) {
			continue
		}
		urls, err := s.signer.Sign(ctx, call, Object{Owner: set.Owner, Conversation: id, Key: frame.ID})
		if err != nil {
			return frameSet{}, unavailable(err)
		}
		if !frameValid(frame) {
			continue
		}
		expiry := urls.ContentExpires
		if urls.ThumbnailExpires.Before(expiry) {
			expiry = urls.ThumbnailExpires
		}
		pair := signedFrame{Frame: frame, CapturedAt: wireTime(frame.Captured), Content: urls.Content, Thumbnail: urls.Thumbnail, Expires: wireTime(expiry)}
		if frame.Role == "banner" {
			out.Banner = &pair
		} else {
			out.Strip = append(out.Strip, pair)
		}
	}
	slices.SortStableFunc(out.Strip, func(a, b signedFrame) int { return a.Captured.Compare(b.Captured) })
	out.Strip = out.Strip[:min(len(out.Strip), StripLimit)]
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
	case errors.Is(err, ErrScreenshotState):
		return &apix.Error{Status: 500, Reason: reasonUnavailable, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	case errors.Is(err, ErrConversationCheck):
		return refusal(503, reasonUnavailable, "Conversation temporarily unavailable")
	case errors.Is(err, ErrHistory):
		return &apix.Error{Status: 402, Reason: reasonHistory, Detail: "A paid plan is required to access this conversation.", Header: map[string]string{"X-Omi-Lock-Reason": "history"}}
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
