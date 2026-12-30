package speakers

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type sampleDeleter interface {
	// allowed runs before each object delete. An error from it stops the work.
	DeleteDirectory(ctx context.Context, c apix.Call, id string, allowed func(context.Context, apix.Call) error) error
	DeleteAdditional(ctx context.Context, c apix.Call, file string, allowed func(context.Context, apix.Call) error) error
	DeletePaths(ctx context.Context, c apix.Call, id string, paths []string, allowed func(context.Context, apix.Call) error) error
	DeleteSample(ctx context.Context, c apix.Call, id, name string, allowed func(context.Context, apix.Call) error) error
}

// Profiles accesses speech samples without downloading audio.
type Profiles interface {
	ProfileStatus
	sampleDeleter
	Audio(context.Context, apix.Call) (*string, error)
	Additional(context.Context, apix.Call) ([]string, error)
	SampleURLs(context.Context, apix.Call, string, []string) ([]string, error)
	Exists(context.Context, apix.Call) (bool, error)
}

type personRemover interface {
	// HoldAccount keeps a legal hold out until release runs. The work uses the returned context.
	HoldAccount(context.Context, apix.Call) (work context.Context, release func(), err error)
	MayDelete(context.Context, apix.Call) error
	DeletePerson(context.Context, apix.Call, string, func(apix.Call) error) error
}

// MountedMetadata adds the lookup used by the expanded profile.
type MountedMetadata interface {
	Metadata
	personRemover
	RetractProfile(context.Context, apix.Call, string, string, func(apix.Call, []string) error) error
	SampleAt(context.Context, apix.Call, string, int) (string, error)
	RemoveSample(context.Context, apix.Call, string, string) error
	SamplePaths(context.Context, apix.Call, string) ([]string, error)
}

// Mounted selects the registered speech and people routes.
func Mounted(metadata MountedMetadata, profile Profiles, clk clock.Clock) apix.Unit {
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
	shown := mutation
	shown.JSONBody = true
	shown.MaxBodyBytes = 64 << 10
	return apix.Unit{Name: "speakers", Reasons: []apix.Reason{"account_gate_busy", "invalid_memory_id", "sample_missing", "sample_changed", "profile_unavailable", "invalid_state", "person_missing", "invalid_person_id"}, Routes: []apix.Route{
		{Method: "DELETE", Pattern: "/v1/users/people/{person_id}", Policy: mutation, Handle: deletePerson(metadata, profile)},
		{Method: "DELETE", Pattern: "/v1/users/people/{person_id}/speech-samples/{sample_index}", Policy: mutation, Handle: deleteSample(metadata, profile)},
		{Method: "DELETE", Pattern: "/v3/speech-profile/expand", Policy: mutation, Handle: deleteExtra(metadata, profile)},
		{Method: "GET", Pattern: "/v1/speaker-tag-prompts/ignored-voices", Policy: ignored, Handle: ignoredVoices(metadata, clk)},
		{Method: "GET", Pattern: "/v1/users/voice-profile-settings", Policy: settings, Handle: apix.NoInputJSON(metadata.Settings)},
		{Method: "GET", Pattern: "/v3/speech-profile", Policy: settings, Handle: apix.NoInputJSON(func(ctx context.Context, c apix.Call) (map[string]bool, error) {
			has, err := profile.Exists(ctx, c)
			return map[string]bool{"has_profile": has}, profileError(err)
		})},
		{Method: "GET", Pattern: "/v3/speech-profile/expand", Policy: mutation, Handle: expand(metadata, profile)},
		{Method: "GET", Pattern: "/v4/speech-profile", Policy: cached, Handle: apix.NoInputJSON(func(ctx context.Context, c apix.Call) (map[string]*string, error) {
			url, err := profile.Audio(ctx, c)
			return map[string]*string{"url": url}, profileError(err)
		})},
		{Method: "PATCH", Pattern: "/v1/users/people/{person_id}/pinned", Policy: mutation, Handle: pin(metadata, clk)},
		{Method: "GET", Pattern: "/v3/speech-profile/status", Policy: cached, Handle: profileStatus(profile)},
		{Method: "POST", Pattern: "/v1/speaker-tag-prompts/shown", Policy: shown, Handle: markShown(metadata, nil, clk)},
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

func expand(metadata MountedMetadata, profile Profiles) apix.HandlerFunc {
	return apix.Typed(func(in apix.Input) (string, *apix.Error) {
		values := in.Query("person_id")
		if len(values) == 0 {
			return "", nil
		}
		id := values[len(values)-1]
		if id == "." || id == ".." || strings.ContainsAny(id, `/\`) {
			return "", &apix.Error{Status: 422, Reason: "invalid_person_id", Detail: "Invalid person_id"}
		}
		return id, nil
	}, func(ctx context.Context, c apix.Call, id string) ([]string, error) {
		if id == "" {
			urls, err := profile.Additional(ctx, c)
			return urls, profileError(err)
		}
		paths, err := metadata.SamplePaths(ctx, c, id)
		if err != nil {
			return nil, profileError(err)
		}
		urls, err := profile.SampleURLs(ctx, c, id, paths)
		return urls, profileError(err)
	}, jsonOutput[[]string])
}
