// Package adminopstail declares the unmounted operations and diagnostics routes.
package adminopstail

import (
	"context"
	"crypto/subtle"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Name identifies this dark unit.
const Name = "adminopstail"

type endpoint struct {
	name, method, path string
	auth               apix.AuthClass
	domain             apix.DataDomain
}

func inventory() []endpoint {
	return []endpoint{
		{"feedback", "POST", "/v1/admin/feedback/reports/{report_date}/generate", apix.AuthAdminKey, apix.DomainChat},
		{"yesterday", "POST", "/v1/admin/feedback/reports/generate-yesterday", apix.AuthAdminKey, apix.DomainChat},
		{"bundle", "POST", "/v1/mobile/device-diagnostics", apix.AuthFirebaseUser, apix.DomainSyncAudio},
		{"chunk", "POST", "/v1/mobile/chunk-diagnostics", apix.AuthFirebaseUser, apix.DomainSyncAudio},
		{"report", "GET", "/memory/admin/users/{uid}/non-active-route-report", apix.AuthAdminKey, apix.DomainMemories},
		{"lifecycle", "POST", "/memory/admin/users/{uid}/short-term-lifecycle/run", apix.AuthAdminKey, apix.DomainMemories},
		{"health", "GET", "/v1/support/health", apix.AuthNone, apix.DomainUserProfile},
		{"resolveAccount", "GET", "/v1/support/account/resolve", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"dossier", "GET", "/v1/support/account/{uid}", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"trace", "GET", "/v1/support/trace/{uid}", apix.AuthSupportCaller, apix.DomainConversations},
		{"conversation", "GET", "/v1/support/conversation/{uid}/{conversation_id}", apix.AuthSupportCaller, apix.DomainConversations},
		{"listHolds", "GET", "/v1/support/holds", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"holdStatus", "GET", "/v1/support/holds/{uid}", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"place", "POST", "/v1/support/holds/{uid}/place", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"release", "POST", "/v1/support/holds/{uid}/release", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"retention", "GET", "/v1/support/retention/{uid}", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"credits", "GET", "/v1/support/credits/{uid}", apix.AuthSupportCaller, apix.DomainBilling},
		{"grant", "POST", "/v1/support/credits/{uid}/grant", apix.AuthSupportCaller, apix.DomainBilling},
		{"revoke", "POST", "/v1/support/credits/{uid}/revoke", apix.AuthSupportCaller, apix.DomainBilling},
		{"exportAccount", "POST", "/v1/support/dsar/{uid}/export", apix.AuthSupportCaller, apix.DomainUserProfile},
		{"uploads", "GET", "/v1/support/held-uploads/{uid}", apix.AuthSupportCaller, apix.DomainSyncAudio},
		{"cancel", "POST", "/v1/support/held-uploads/{uid}/cancel", apix.AuthSupportCaller, apix.DomainSyncAudio},
		{"channel", "PUT", "/v1/users/release-channel", apix.AuthFirebaseUser, apix.DomainUserProfile},
		{"runs", "GET", "/v1/dream/runs", apix.AuthFirebaseUser, apix.DomainMemories},
		{"canary", "POST", "/v2/dream-agent/canary", apix.AuthInternalOIDC, apix.DomainMemories},
		{"dreamSweep", "POST", "/v2/dream-agent/sweep", apix.AuthInternalOIDC, apix.DomainMemories},
		{"submit", "POST", "/v2/internal/app-review-config/submissions", apix.AuthSignedToken, apix.DomainApps},
		{"reviewSweep", "POST", "/v2/app-review-config/sweep", apix.AuthInternalOIDC, apix.DomainApps},
		{"retry", "POST", "/v2/summary-auto-retry/sweep", apix.AuthInternalOIDC, apix.DomainConversations},
		{"prompts", "GET", "/v2/desktop/prompts", apix.AuthFirebaseUser, apix.DomainUserProfile},
	}
}

// Declaration describes the unit without mounting it.
func Declaration() apix.Unit { return build(nil) }

// Unit requires explicit dependencies. The shell owns credential authentication.
func Unit(p Ports) (apix.Unit, error) {
	if p.Clock == nil || p.Store == nil || p.Jobs == nil || p.Storage == nil || p.Reports == nil || p.Inspections == nil || p.Customer == nil || p.Balance == nil || p.Retention == nil || p.Support == nil || p.Commands == nil || p.Audit == nil || p.Diagnostics == nil {
		return apix.Unit{}, errors.New("adminopstail: incomplete dependencies")
	}
	return build(&p), nil
}

func build(p *Ports) apix.Unit {
	u := apix.Unit{Name: Name, Reasons: []apix.Reason{"ops_unavailable"}}
	for _, e := range inventory() {
		r := apix.Route{Method: e.method, Pattern: e.path, Policy: e.policy()}
		if p != nil {
			if e.auth == apix.AuthSignedToken {
				r.Verify = p.verify
			}
			r.Handle = e.handle(p.serve)
		}
		u.Routes = append(u.Routes, r)
	}
	return u
}

// handle checks the principal and maps unknown port faults to 503 around serve.
func (e endpoint) handle(serve func(context.Context, apix.Call, request) (apix.Output, error)) apix.HandlerFunc {
	return apix.Typed(e.decode, func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
		if !slices.Contains(e.policy().Auth, c.Principal().Class) || !e.authorized(c) {
			return apix.Output{}, fault(403, "access denied")
		}
		if err := c.Err(); err != nil {
			return apix.Output{}, err
		}
		out, err := serve(ctx, c, q)
		var known *apix.Error
		if err != nil && !errors.As(err, &known) {
			return apix.Output{}, fault(503, "operation unavailable")
		}
		return out, err
	}, func(out apix.Output) apix.Output { return out })
}

func (e endpoint) authorized(c apix.Call) bool {
	if e.auth == apix.AuthFirebaseUser {
		return validID(c.Tenant(), 128)
	}
	if e.auth == apix.AuthInternalOIDC {
		scope := "tasks"
		return slices.Contains(c.Principal().Scopes, scope)
	}
	if e.auth == apix.AuthAdminKey {
		header := "X-Admin-Key"
		if strings.HasPrefix(e.path, "/memory/") {
			header = "Secret-Key"
		}
		return c.Principal().RateKey != "" && slices.Contains(c.Principal().Scopes, header)
	}
	if e.auth == apix.AuthSupportCaller {
		return c.Principal().RateKey != ""
	}
	return true
}

func (p Ports) verify(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	token := in.Header("X-Review-Config-Token")
	if token == "" || subtle.ConstantTimeCompare([]byte(token), []byte(p.Config.ReviewToken)) != 1 {
		return apix.Principal{}, fault(401, "invalid submission token")
	}
	return apix.Principal{Class: apix.AuthSignedToken}, nil
}

func (e endpoint) policy() apix.Policy {
	p := apix.Policy{Auth: []apix.AuthClass{e.auth}, Effect: apix.EffectMutation, Deletion: apix.GateNone, Surface: apix.SurfaceAdmin, DataDomain: e.domain, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone}
	if e.method == "GET" && e.auth != apix.AuthSupportCaller {
		p.Effect = apix.EffectPureRead
	}
	if e.auth == apix.AuthFirebaseUser {
		p.Surface = apix.SurfaceFirstPartyApp
		p.Deletion = apix.GateEnforced
	}
	if e.auth == apix.AuthInternalOIDC {
		p.Surface = apix.SurfaceInternalTask
		p.Timeout = apix.TimeoutSyncJob
		p.Headers = []string{"X-CloudScheduler-JobName", "X-CloudScheduler-ScheduleTime", "X-CloudTasks-TaskRetryCount"}
	}
	if e.auth == apix.AuthSupportCaller {
		p.Headers = []string{"X-Support-Ticket", "X-Support-Actor", "X-Support-Reason", "X-Support-Agent"}
		if e.method == "POST" {
			p.MaxBodyBytes = 65536
		}
	}
	switch e.name {
	case "bundle":
		p.MaxBodyBytes = encodedLimit + 1024
		p.RateLimit = uploadLimit("memories:modify", 120)
	case "chunk":
		p.MaxBodyBytes = 128 << 10
		p.RateLimit = uploadLimit("diagnostics:chunk-upload", 96)
	case "channel":
		p.MaxBodyBytes = 4096
	case "submit":
		p.MaxBodyBytes = 4096
		p.Surface = apix.SurfaceInternalControlPlane
		p.RateLimit = apix.RateLimit{Name: "app_review_config_submission", Subject: apix.SubjectIP, Max: 10, Window: time.Minute, Outage: apix.OutageRefuse}
	case "health":
		p.Surface = apix.SurfaceMonitoring
	case "prompts":
		// Python's get_current_user_uid also admits the admin-key UID form.
		p.Auth = append(p.Auth, apix.AuthAdminKeyUID)
	}
	return p
}

func uploadLimit(name string, maxRequests int) apix.RateLimit {
	return apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: maxRequests, Window: time.Hour, Outage: apix.OutageAllow}
}

// SupportUnit is mounted only by the IAM-protected support service.
func SupportUnit(p Ports) (apix.Unit, error) {
	if p.Retention == nil || p.Inspections == nil || p.Customer == nil || p.Balance == nil || p.Store == nil || p.Audit == nil || p.Clock == nil {
		return apix.Unit{}, errors.New("support: incomplete dependencies")
	}
	u := build(&p)
	u.Name = "support-ops"
	u.Routes = slices.DeleteFunc(u.Routes, func(r apix.Route) bool {
		switch r.Pattern {
		case "/v1/support/retention/{uid}", "/v1/support/health", "/v1/support/credits/{uid}", "/v1/support/holds", "/v1/support/account/{uid}", "/v1/support/held-uploads/{uid}", "/v1/support/account/resolve", "/v1/support/trace/{uid}", "/v1/support/credits/{uid}/revoke", "/v1/support/credits/{uid}/grant":
			return false
		}
		return true
	})
	return u, nil
}
