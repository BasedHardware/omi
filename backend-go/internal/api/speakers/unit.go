// Package speakers serves speech-profile status and speaker metadata.
package speakers

import (
	"context"
	"errors"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// ErrPersonMissing indicates a missing or invalid stored person.
var ErrPersonMissing = errors.New("speakers: person not found")

// SpeechStatus is the consolidated profile status.
type SpeechStatus struct {
	HasProfile      bool    `json:"has_profile"`
	DurationSeconds float64 `json:"duration_seconds"`
	SampleCount     int     `json:"sample_count"`
	URL             *string `json:"url"`
}

// VoiceSettings contains the two voice-profile preferences.
type VoiceSettings struct {
	PromptsEnabled bool `json:"speaker_tag_prompts_enabled"`
	SaveOther      bool `json:"save_other_voice_profiles"`
}

// IgnoredVoice is the metadata for a single visible ignored voice.
type IgnoredVoice struct {
	ConversationID string  `json:"conversation_id"`
	SpeakerID      int64   `json:"speaker_id"`
	IgnoredAt      string  `json:"ignored_at"`
	Title          string  `json:"conversation_title"`
	StartedAt      *string `json:"conversation_started_at"`
}

// Metadata owns the fenced reads and metadata transactions for the request tenant.
type Metadata interface {
	MarkShown(context.Context, apix.Call, time.Time, []string, bool) (bool, error)
	Dismiss(context.Context, apix.Call, time.Time) error
	IgnoredVoices(context.Context, apix.Call, time.Time) ([]IgnoredVoice, error)
	Settings(context.Context, apix.Call) (VoiceSettings, error)
	Pin(context.Context, apix.Call, time.Time, string, bool) (map[string]any, error)
}

// ProfileStatus reads only object metadata, signed URLs and the cached duration.
type ProfileStatus interface {
	Status(context.Context, apix.Call) (SpeechStatus, error)
}

// ProductEvent sends a best-effort event before the request returns.
type ProductEvent func(ctx context.Context, call apix.Call, name string, properties map[string]any)

// Unit declares the six manifest-reviewed Slice 1 routes.
func Unit(metadata Metadata, profile ProfileStatus, emit ProductEvent, clk clock.Clock) apix.Unit {
	policy := apix.Policy{
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		BYOK: apix.BYOKValidate, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
	shown := policy
	shown.MaxBodyBytes = 64 << 10
	ignored := policy
	ignored.DataDomain = apix.DomainConversations

	return apix.Unit{Name: "speakers", Reasons: []apix.Reason{"person_missing", "profile_unavailable"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v3/speech-profile/status", Policy: policy, Handle: profileStatus(profile)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/shown", Policy: shown, Handle: markShown(metadata, emit, clk)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/dismiss", Policy: policy, Handle: dismiss(metadata, clk)},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/ignored-voices", Policy: ignored, Handle: ignoredVoices(metadata, clk)},
		{Method: "GET", Pattern: "/v1/users/voice-profile-settings", Policy: policy, Handle: read(metadata.Settings)},
		{Method: "PATCH", Pattern: "/v1/users/people/{person_id}/pinned", Policy: policy, Handle: pin(metadata, clk)},
	}}
}

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func jsonOutput[T any](body T) apix.Output { return apix.Output{Body: body} }

func read[T any](fn func(context.Context, apix.Call) (T, error)) apix.HandlerFunc {
	return apix.Typed(empty, func(ctx context.Context, call apix.Call, _ struct{}) (T, error) {
		return fn(ctx, call)
	}, jsonOutput[T])
}

func profileStatus(profile ProfileStatus) apix.HandlerFunc {
	return read(func(ctx context.Context, call apix.Call) (SpeechStatus, error) {
		status, err := profile.Status(ctx, call)
		if err == nil && !math.IsNaN(status.DurationSeconds) && !math.IsInf(status.DurationSeconds, 0) {
			return status, nil
		}
		return SpeechStatus{}, &apix.Error{
			Status: 500, Reason: "profile_unavailable", Raw: []byte("Internal Server Error"),
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
		}
	})
}

func markShown(metadata Metadata, emit ProductEvent, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(decodeShown, func(ctx context.Context, call apix.Call, req shownRequest) (map[string]bool, error) {
		first, err := metadata.MarkShown(ctx, call, clk.Now().UTC(), req.ids, req.setShown)
		if err != nil {
			return nil, err
		}
		if req.setShown {
			emit(ctx, call, "Speaker Tag Prompts Shown", map[string]any{"prompt_count": len(req.ids), "first_time": first})
		}
		return map[string]bool{"first_time": req.setShown && first}, nil
	}, jsonOutput[map[string]bool])
}

func dismiss(metadata Metadata, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(empty, func(ctx context.Context, call apix.Call, _ struct{}) (struct{}, error) {
		return struct{}{}, metadata.Dismiss(ctx, call, clk.Now().UTC())
	}, func(struct{}) apix.Output { return apix.Output{Status: 204} })
}

func ignoredVoices(metadata Metadata, clk clock.Clock) apix.HandlerFunc {
	return read(func(ctx context.Context, call apix.Call) (map[string][]IgnoredVoice, error) {
		voices, err := metadata.IgnoredVoices(ctx, call, clk.Now().UTC())
		return map[string][]IgnoredVoice{"voices": voices}, err
	})
}

func pin(metadata Metadata, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(decodePin, func(ctx context.Context, call apix.Call, req pinRequest) (map[string]any, error) {
		person, err := metadata.Pin(ctx, call, clk.Now().UTC(), req.person, req.value)
		if errors.Is(err, ErrPersonMissing) {
			return nil, &apix.Error{Status: 404, Reason: "person_missing", Detail: "Person not found"}
		}
		return person, err
	}, jsonOutput[map[string]any])
}
