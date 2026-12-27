package speakers

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Profiles checks object metadata without downloading audio.
type Profiles interface {
	ProfileStatus
	Exists(context.Context, apix.Call) (bool, error)
}

// Mounted excludes the draft shown and pin routes until their effects are replayed.
func Mounted(metadata Metadata, profile Profiles, clk clock.Clock) apix.Unit {
	settings := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	settings.BYOK = apix.BYOKValidate
	cached := settings
	cached.Effect = apix.EffectReadWithCache
	ignored := settings
	ignored.Headers = []string{"X-App-Platform", "X-App-Version"}
	ignored.DataDomain = apix.DomainConversations
	mutation := settings
	mutation.Effect = apix.EffectMutation
	mutation.AuthActivity = apix.AuthWithActivityHooks
	return apix.Unit{Name: "speakers", Reasons: []apix.Reason{"profile_unavailable", "invalid_state"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/ignored-voices", Policy: ignored, Handle: ignoredVoices(metadata, clk)},
		{Method: "GET", Pattern: "/v1/users/voice-profile-settings", Policy: settings, Handle: apix.NoInputJSON(metadata.Settings)},
		{Method: "GET", Pattern: "/v3/speech-profile", Policy: settings, Handle: apix.NoInputJSON(func(ctx context.Context, c apix.Call) (map[string]bool, error) {
			has, err := profile.Exists(ctx, c)
			return map[string]bool{"has_profile": has}, profileError(err)
		})},
		{Method: "GET", Pattern: "/v3/speech-profile/status", Policy: cached, Handle: profileStatus(profile)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/dismiss", Policy: mutation, Handle: dismiss(metadata, clk)},
	}}
}

func profileError(err error) error {
	if err == nil {
		return nil
	}
	return internalError("profile_unavailable")
}

func internalError(reason apix.Reason) *apix.Error {
	return &apix.Error{Status: 500, Reason: reason, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}
