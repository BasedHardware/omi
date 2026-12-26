// Package integrations owns the Slice 1a HTTP surface and admission policies.
package integrations

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit-specific reasons registered with the HTTP shell.
const (
	ReadFailed    apix.Reason = "integration_read_failed"
	PlansUnported apix.Reason = "plans_unported"
)

// Handlers binds each route to its typed implementation.
type Handlers struct {
	Status     apix.HandlerFunc
	Onboarding apix.HandlerFunc
	XStatus    apix.HandlerFunc
	Posts      apix.HandlerFunc
	Meeting    apix.HandlerFunc
	Meetings   apix.HandlerFunc
	Links      apix.HandlerFunc
	Jobs       apix.HandlerFunc
	Job        apix.HandlerFunc
}

// Reasons lists the unit-specific outcomes accepted by the shell.
func Reasons() []apix.Reason {
	return []apix.Reason{ReadFailed, PlansUnported}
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

func (h Handlers) userRoutes() []apix.Route {
	policy := userPolicy()
	jobs := policy
	jobs.Effect = apix.EffectMutation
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
		{Method: "GET", Pattern: "/v1/import/jobs", Policy: jobs,
			Handle: h.Jobs},
		{Method: "GET", Pattern: "/v1/import/jobs/{job_id}", Policy: jobs,
			Handle: h.Job},
	}
}
