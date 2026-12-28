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

// ErrInvalidState marks a stored value that Python cannot interpret.
var ErrInvalidState = errors.New("speakers: invalid state")

// ErrPersonMissing indicates a missing or invalid stored person.
var ErrPersonMissing = errors.New("speakers: person not found")

// SpeechStatus is the consolidated profile status.
type SpeechStatus struct {
	HasProfile      bool       `json:"has_profile"`
	DurationSeconds apix.Float `json:"duration_seconds"`
	SampleCount     int        `json:"sample_count"`
	URL             *string    `json:"url"`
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
	IgnoredVoices(context.Context, apix.Call, time.Time, string, string) ([]IgnoredVoice, error)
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
	settings := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	settings.BYOK = apix.BYOKValidate
	status := settings
	status.Effect = apix.EffectReadWithCache
	ignored := settings
	ignored.Headers = []string{"X-App-Platform", "X-App-Version"}
	ignored.DataDomain = apix.DomainConversations
	mutation := settings
	mutation.Effect = apix.EffectMutation
	shown := mutation
	shown.MaxBodyBytes = 64 << 10
	shown.JSONBody = true

	return apix.Unit{Name: "speakers", Reasons: []apix.Reason{"person_missing", "profile_unavailable"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v3/speech-profile/status", Policy: status, Handle: profileStatus(profile)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/shown", Policy: shown, Handle: markShown(metadata, emit, clk)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/dismiss", Policy: mutation, Handle: dismiss(metadata, clk)},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/ignored-voices", Policy: ignored, Handle: ignoredVoices(metadata, clk)},
		{Method: "GET", Pattern: "/v1/users/voice-profile-settings", Policy: settings, Handle: apix.NoInputJSON(metadata.Settings)},
		{Method: "PATCH", Pattern: "/v1/users/people/{person_id}/pinned", Policy: mutation, Handle: pin(metadata, clk)},
	}}
}

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func jsonOutput[T any](body T) apix.Output { return apix.Output{Body: body} }

func profileStatus(profile ProfileStatus) apix.HandlerFunc {
	return apix.NoInputJSON(func(ctx context.Context, call apix.Call) (SpeechStatus, error) {
		status, err := profile.Status(ctx, call)
		if err == nil && !math.IsNaN(float64(status.DurationSeconds)) && !math.IsInf(float64(status.DurationSeconds), 0) {
			return status, nil
		}
		return SpeechStatus{}, internalError("profile_unavailable")
	})
}

func markShown(metadata Metadata, emit ProductEvent, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(decodeShown, func(ctx context.Context, call apix.Call, req shownRequest) (map[string]bool, error) {
		first, err := metadata.MarkShown(ctx, call, clk.Now().UTC(), req.ids, req.setShown)
		if errors.Is(err, ErrInvalidState) {
			return nil, internalError("invalid_state")
		}
		if err != nil {
			return nil, err
		}
		if req.setShown && emit != nil {
			emit(ctx, call, "Speaker Tag Prompts Shown", map[string]any{"prompt_count": len(req.ids), "first_time": first})
		}
		return map[string]bool{"first_time": req.setShown && first}, nil
	}, jsonOutput[map[string]bool])
}

func dismiss(metadata Metadata, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(empty, func(ctx context.Context, call apix.Call, _ struct{}) (struct{}, error) {
		err := metadata.Dismiss(ctx, call, clk.Now().UTC())
		if errors.Is(err, ErrInvalidState) {
			return struct{}{}, internalError("invalid_state")
		}
		return struct{}{}, err
	}, func(struct{}) apix.Output { return apix.Output{Status: 204} })
}

func ignoredVoices(metadata Metadata, clk clock.Clock) apix.HandlerFunc {
	decode := func(in apix.Input) ([2]string, *apix.Error) {
		return [2]string{in.Header("X-App-Platform"), in.Header("X-App-Version")}, nil
	}
	return apix.Typed(decode, func(ctx context.Context, call apix.Call, client [2]string) (map[string][]IgnoredVoice, error) {
		voices, err := metadata.IgnoredVoices(ctx, call, clk.Now().UTC(), client[0], client[1])
		if errors.Is(err, ErrInvalidState) {
			return nil, internalError("invalid_state")
		}
		return map[string][]IgnoredVoice{"voices": voices}, err
	}, jsonOutput[map[string][]IgnoredVoice])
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
