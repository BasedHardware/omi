package conversations

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrPrivate refuses an unavailable public share.
var ErrPrivate = errors.New("conversation is private")

// Photo is the owner-only photo payload.
type Photo struct {
	ID          *string   `json:"id"`
	Base64      string    `json:"base64"`
	StorageID   *string   `json:"storage_id"`
	ContentType *string   `json:"content_type"`
	Description *string   `json:"description"`
	CreatedAt   time.Time `json:"created_at"`
	Discarded   bool      `json:"discarded"`
	Protection  *string   `json:"data_protection_level"`
}

type mediaReader interface {
	Photos(context.Context, apix.Call, DetailRead) ([]json.RawMessage, error)
	Transcripts(context.Context, apix.Call, DetailRead) (map[string][]json.RawMessage, error)
	Recording(context.Context, apix.Call, string) (bool, error)
	Shared(context.Context, apix.Call, string) (Detail, error)
}

func mediaRoutes(reader mediaReader, policy apix.Policy) []apix.Route {
	policy.Headers = []string{platformHeader, versionHeader}
	photoPolicy := policy
	photoPolicy.RateLimit = apix.RateLimit{
		Name: "frame_requests:read", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow,
	}
	public := policy
	public.Headers = nil
	public.Auth = []apix.AuthClass{apix.AuthNone}
	public.Deletion = apix.GateNone
	public.Surface = apix.SurfaceSharedPublic
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/photos", Policy: photoPolicy,
			Handle: media(reader.Photos, jsonOutput)},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/transcripts", Policy: policy,
			Handle: media(reader.Transcripts, jsonOutput)},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/recording", Policy: policy,
			Handle: media(func(ctx context.Context, call apix.Call, q DetailRead) (bool, error) {
				return reader.Recording(ctx, call, q.ID)
			}, func(exists bool) apix.Output {
				return jsonOutput(map[string]bool{"has_recording": exists})
			})},
		{Method: "GET", Pattern: "/v1/conversations/{conversation_id}/shared", Policy: public,
			Handle: media(func(ctx context.Context, call apix.Call, q DetailRead) (Detail, error) {
				return reader.Shared(ctx, call, q.ID)
			}, renderShared)},
	}
}

func media[T any](read func(context.Context, apix.Call, DetailRead) (T, error), render func(T) apix.Output) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (DetailRead, *apix.Error) {
		return DetailRead{ID: in.Path("conversation_id"), Platform: in.Header(platformHeader), AppVersion: in.Header(versionHeader)}, nil
	}, func(ctx context.Context, call apix.Call, q DetailRead) (T, error) {
		result, err := read(ctx, call, q)
		if call.Principal().Class == apix.AuthNone && errors.Is(err, ErrUnsupported) {
			return result, &apix.Error{Status: 503, Reason: unavailable, Header: map[string]string{"Retry-After": "2"},
				Detail: map[string]string{"code": "conversation_processing_retryable", "message": "Conversation processing is temporarily unavailable. Please retry."}}
		}
		return result, responseError(err)
	}, render)
}

func renderShared(row Detail) apix.Output {
	full := Render(row)
	body := make(map[string]any)
	for _, key := range []string{"id", "created_at", "started_at", "finished_at", "language", "source",
		"status", "visibility", "structured", "apps_results"} {
		body[key] = full[key]
	}
	plugins := make([]map[string]any, 0, len(row.AppResults))
	for _, app := range row.AppResults {
		plugins = append(plugins, map[string]any{"plugin_id": app.AppID, "content": app.Content})
	}
	body["plugins_results"] = plugins
	if note, ok := body["structured"].(map[string]any); ok {
		sharedNote(row, note)
	}
	segments := make([]map[string]any, 0, len(row.Segments))
	for _, segment := range row.Segments {
		line := map[string]any{
			"id": segment.ID, "text": segment.Text, "speaker": segment.Speaker, "speaker_id": segment.SpeakerID,
			"is_user": segment.IsUser, "person_id": segment.PersonID, "start": segment.Start, "end": segment.End,
		}
		if segment.OriginalText != nil {
			line["original_text"] = *segment.OriginalText
		}
		segments = append(segments, line)
	}
	body["transcript_segments"] = segments
	body["people"] = append([]SharedPerson{}, row.SharedPeople...)
	return apix.Output{Body: body, Header: map[string]string{"Cache-Control": "no-store, private", "Vary": "Authorization"}}
}
