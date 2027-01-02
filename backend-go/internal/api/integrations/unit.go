// Package integrations owns the Slice 1a HTTP surface and admission policies.
package integrations

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Unit-specific reasons registered with the HTTP shell.
const (
	ReadFailed    apix.Reason = "integration_read_failed"
	PlansUnported apix.Reason = "plans_unported"
	ViewUnported  apix.Reason = "integration_view_unported"
)

// Handlers binds each route to its typed implementation.
type Handlers struct {
	Status        apix.HandlerFunc
	Onboarding    apix.HandlerFunc
	XStatus       apix.HandlerFunc
	Posts         apix.HandlerFunc
	Meeting       apix.HandlerFunc
	Meetings      apix.HandlerFunc
	Links         apix.HandlerFunc
	Jobs          apix.HandlerFunc
	Job           apix.HandlerFunc
	Memories      apix.HandlerFunc
	Conversations apix.HandlerFunc
	Search        apix.HandlerFunc
	Tasks         apix.HandlerFunc
}

// Reasons lists the unit-specific outcomes accepted by the shell.
func Reasons() []apix.Reason {
	return []apix.Reason{ReadFailed, PlansUnported, ViewUnported}
}

// Unit declares the integration surface.
func Unit(h Handlers) apix.Unit {
	u := UserUnit(h)
	u.Routes = append(u.Routes, h.appRoutes()...)
	return u
}

// UserUnit declares only first-party routes, without developer-key admission.
func UserUnit(h Handlers) apix.Unit {
	return apix.Unit{Name: "integrations", Reasons: Reasons(), Routes: h.userRoutes()}
}

func userPolicy() apix.Policy {
	return apix.Policy{
		// Python get_current_user_uid can record device activity and recover content.
		Effect: apix.EffectPureRead, AuthActivity: apix.AuthWithActivityHooks,
		Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
		MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
}

// readLimit declares a Python read bucket. The handler charges it for both app:{app_id} and
// app:{app_id}:uid:{uid}, keys the shell cannot make.
func readLimit(name string, perHour int) apix.RateLimit {
	return apix.RateLimit{Name: "integration:" + name, Subject: apix.SubjectCustom, Max: perHour, Window: time.Hour, Outage: apix.OutageRefuse}
}

func appPolicy(domain apix.DataDomain, maxBody int64, limit apix.RateLimit) apix.Policy {
	return apix.Policy{
		Effect:   apix.EffectPureRead,
		Auth:     []apix.AuthClass{apix.AuthDevAPIKey},
		Deletion: apix.GateEnforced, RateLimit: limit, Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, JSONBody: maxBody != apix.BodyNone, Surface: apix.SurfaceDeveloperAPI, DataDomain: domain,
	}
}

func (h Handlers) userRoutes() []apix.Route {
	policy := userPolicy()
	links := policy
	links.Effect = apix.EffectReadWithCache

	return []apix.Route{
		{Method: "GET", Pattern: "/v1/integrations/{app_key}", Policy: policy,
			Handle: h.Status},
		{Method: "GET", Pattern: "/v1/calendar/onboarding/status", Policy: policy,
			Handle: h.Onboarding},
		{Method: "GET", Pattern: "/v1/x/connection-status", Policy: policy,
			Handle: h.XStatus},
		{Method: "GET", Pattern: "/v1/x/posts", Policy: policy,
			Handle: h.Posts},
		{Method: "GET", Pattern: "/v1/calendar/meetings/{meeting_id}", Policy: policy,
			Handle: h.Meeting},
		{Method: "GET", Pattern: "/v1/calendar/meetings", Policy: policy,
			Handle: h.Meetings},
		{Method: "GET", Pattern: "/v1/messaging/links", Policy: links,
			Handle: h.Links},
		{Method: "GET", Pattern: "/v1/import/jobs", Policy: policy,
			Handle: h.Jobs},
		{Method: "GET", Pattern: "/v1/import/jobs/{job_id}", Policy: policy,
			Handle: h.Job},
	}
}

func (h Handlers) appRoutes() []apix.Route {
	return []apix.Route{
		{Method: "GET", Pattern: "/v2/integrations/{app_id}/memories",
			Policy: appPolicy(apix.DomainMemories, apix.BodyNone, readLimit("memories_read", 120)), Handle: h.Memories},
		{Method: "GET", Pattern: "/v2/integrations/{app_id}/conversations",
			Policy: appPolicy(apix.DomainConversations, apix.BodyNone, readLimit("conversations_read", 60)), Handle: h.Conversations},
		{Method: "POST", Pattern: "/v2/integrations/{app_id}/search/conversations",
			Policy: appPolicy(apix.DomainConversations, 64<<10, readLimit("search", 60)), Handle: h.Search},
		{Method: "GET", Pattern: "/v2/integrations/{app_id}/tasks",
			Policy: appPolicy(apix.DomainActionItems, apix.BodyNone, readLimit("tasks_read", 120)), Handle: h.Tasks},
	}
}
