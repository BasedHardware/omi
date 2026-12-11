package integrationsstore

import (
	"net/http"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type unit struct {
	store    *Store
	plans    Plans
	channels ChannelConfig
	views    Views
}

// Unit declares exactly the 13 Slice 1a routes. Its developer-key authenticator
// is store, installed as apix.AuthDevAPIKey by the caller.
func Unit(store *Store, plans Plans, channels ChannelConfig, views Views) apix.Unit {
	u := unit{store: store, plans: plans, channels: channels, views: views}
	return apix.Unit{Name: "integrations", Reasons: []apix.Reason{readFailed, plansUnported, viewUnported},
		Routes: append(u.userRoutes(), u.appRoutes()...)}
}

func userPolicy() apix.Policy {
	return apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
}

func appPolicy(domain apix.DataDomain, maxBody int64) apix.Policy {
	return apix.Policy{
		Auth:     []apix.AuthClass{apix.AuthDevAPIKey},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Surface: apix.SurfaceDeveloperAPI, DataDomain: domain,
	}
}

func (u unit) userRoutes() []apix.Route {
	policy := userPolicy()
	s := u.store
	return []apix.Route{
		{Method: http.MethodGet, Pattern: "/v1/integrations/{app_key}", Policy: policy,
			Handle: apix.Typed(pathValue("app_key"), s.status, body)},
		{Method: http.MethodGet, Pattern: "/v1/calendar/onboarding/status", Policy: policy,
			Handle: apix.Typed(empty, s.onboarding, body)},
		{Method: http.MethodGet, Pattern: "/v1/x/connection-status", Policy: policy,
			Handle: apix.Typed(empty, s.xStatus, body)},
		{Method: http.MethodGet, Pattern: "/v1/x/posts", Policy: policy,
			Handle: apix.Typed(decodePosts, s.posts, body)},
		{Method: http.MethodGet, Pattern: "/v1/calendar/meetings/{meeting_id}", Policy: policy,
			Handle: apix.Typed(pathValue("meeting_id"), s.meeting, body)},
		{Method: http.MethodGet, Pattern: "/v1/calendar/meetings", Policy: policy,
			Handle: apix.Typed(decodeMeetings, s.meetings, body)},
		{Method: http.MethodGet, Pattern: "/v1/messaging/links", Policy: policy,
			Handle: apix.Typed(empty, u.links, body)},
		{Method: http.MethodGet, Pattern: "/v1/import/jobs", Policy: policy,
			Handle: apix.Typed(decodeJobs, s.jobs, body)},
		{Method: http.MethodGet, Pattern: "/v1/import/jobs/{job_id}", Policy: policy,
			Handle: apix.Typed(pathValue("job_id"), s.job, body)},
	}
}

func (u unit) appRoutes() []apix.Route {
	return []apix.Route{
		{Method: http.MethodGet, Pattern: "/v2/integrations/{app_id}/memories",
			Policy: appPolicy(apix.DomainMemories, apix.BodyNone), Handle: apix.Typed(decodeMemories, u.memories, body)},
		{Method: http.MethodGet, Pattern: "/v2/integrations/{app_id}/conversations",
			Policy: appPolicy(apix.DomainConversations, apix.BodyNone), Handle: apix.Typed(decodeConversations, u.conversations, body)},
		{Method: http.MethodPost, Pattern: "/v2/integrations/{app_id}/search/conversations",
			Policy: appPolicy(apix.DomainConversations, 64<<10), Handle: apix.Typed(decodeSearch, u.search, body)},
		{Method: http.MethodGet, Pattern: "/v2/integrations/{app_id}/tasks",
			Policy: appPolicy(apix.DomainActionItems, apix.BodyNone), Handle: apix.Typed(decodeTasks, u.tasks, body)},
	}
}

func body[T any](value T) apix.Output { return apix.Output{Body: value} }

func empty(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func pathValue(name string) func(apix.Input) (string, *apix.Error) {
	return func(in apix.Input) (string, *apix.Error) { return in.Path(name), nil }
}
