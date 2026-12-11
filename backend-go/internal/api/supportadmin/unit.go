package supportadmin

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	reasonAuditUnavailable apix.Reason = "support_audit_unavailable"
	reasonAuditIncomplete  apix.Reason = "support_audit_incomplete"
	reasonTargetDeleting   apix.Reason = "target_deleting"
	reasonUnavailable      apix.Reason = "support_read_unavailable"
	reasonNotFound         apix.Reason = "support_record_not_found"
	reasonCache            apix.Reason = "cache_invalidate_failed"
)

// Config mirrors the fair-use read settings. The admin routes also require the
// caller to supply the corresponding dedicated AuthAdminKey authenticator.
type Config struct {
	AdminConfigured bool
	FairUseEnabled  bool
	DecayEnabled    bool
	QuietPeriod     time.Duration
	DailyMS         int64
	ThreeDayMS      int64
	WeeklyMS        int64
	DGBudgetMS      int64
}

type service struct {
	ports Ports
	cfg   Config
}

type handler func(context.Context, apix.Call, request) (apix.Output, error)

type route struct {
	method, path string
	auth         apix.AuthClass
	domain       apix.DataDomain
	content      bool
	aggregate    bool
	decode       func(apix.Input) (request, *apix.Error)
	run          handler
}

type request struct {
	target     TargetUID
	attributes Attributes
	ticket     string
	reason     string
	email      string
	limit      int
	chunk      ChunkQuery
	state      TargetState
	locator    CaseLocator
}

// Reasons declares the support-admin request outcome labels.
func Reasons() []apix.Reason {
	return []apix.Reason{
		reasonAuditUnavailable, reasonAuditIncomplete, reasonTargetDeleting, reasonUnavailable,
		reasonNotFound, reasonCache,
	}
}

// Unit builds Slice 1 for a dependency-complete staged shell.
func Unit(cfg Config, p Ports) apix.Unit {
	u := apix.Unit{Name: "support-admin", Reasons: Reasons()}
	if p.Clock == nil {
		return u
	}
	s := service{ports: p, cfg: cfg}
	for _, r := range append(s.operatorRoutes(), s.fairStatusRoutes()...) {
		u.Routes = append(u.Routes, s.mount(r))
	}
	return u
}

func (s service) operatorRoutes() []route {
	p := s.ports
	if p.Identity == nil || p.Audit == nil {
		return nil
	}
	var routes []route
	if p.Targets != nil && p.Directory != nil && p.FairUse != nil {
		if p.Accounts != nil {
			routes = append(routes, route{"GET", "/v1/support/lookup", apix.AuthSupportCaller, apix.DomainUserProfile,
				false, false, decodeLookup, s.lookup})
		}
		if p.Conversations != nil {
			routes = append(routes, route{"GET", "/v1/support/trace", apix.AuthSupportCaller, apix.DomainConversations,
				false, false, decodeTrace, s.trace})
		}
	}
	if s.cfg.AdminConfigured {
		routes = append(routes, s.adminRoutes()...)
	}
	return routes
}

func (s service) adminRoutes() []route {
	p := s.ports
	a := apix.AuthAdminKey
	var routes []route
	if p.FairUse != nil {
		routes = append(routes, route{"GET", "/v1/admin/fair-use/flagged", a, apix.DomainBilling,
			false, true, decodeFlagged, s.flagged})
	}
	if p.FairUse != nil && p.Targets != nil {
		routes = append(routes, route{"GET", "/v1/admin/fair-use/case/{case_ref}", a, apix.DomainBilling,
			true, false, decodeCase, s.caseDetail})
		if p.Meter != nil {
			routes = append(routes, route{"GET", "/v1/admin/fair-use/user/{uid}", a, apix.DomainBilling,
				true, false, decodeTarget, s.userDetail})
		}
	}
	if p.Feedback != nil {
		routes = append(routes,
			route{"GET", "/v1/admin/feedback/reports", a, apix.DomainChat, false, true, decodeReportDates, s.reportDates},
			route{"GET", "/v1/admin/feedback/reports/{report_date}", a, apix.DomainChat, false, true, decodeReport, s.report})
		if p.Targets != nil && p.Chat != nil {
			routes = append(routes, route{"GET", "/v1/admin/feedback/events/{event_id}/context", a, apix.DomainChat,
				true, false, decodeContext, s.feedbackContext})
		}
	}
	if p.Targets != nil && p.Diagnostics != nil {
		routes = append(routes, route{"GET", "/v1/admin/device-diagnostics/{ticket}", a, apix.DomainSyncAudio,
			true, false, decodeTicket, s.diagnostics})
	}
	if p.Targets != nil && p.Chunks != nil && p.Ledger != nil {
		routes = append(routes, route{"POST", "/v1/admin/chunk-diagnostics/lookup", a, apix.DomainSyncAudio,
			true, false, decodeChunk, s.chunkLookup})
	}
	return routes
}

func (s service) fairStatusRoutes() []route {
	p := s.ports
	if p.FairUse == nil || p.Targets == nil || p.Meter == nil || p.Expiry == nil {
		return nil
	}
	return []route{
		{"GET", "/v1/fair-use/case/{case_ref}/status", apix.AuthNone, apix.DomainBilling, false, false, decodeCase, s.publicCase},
		{"GET", "/v1/fair-use/status", apix.AuthFirebaseUser, apix.DomainBilling, false, false, emptyRequest, s.userStatus},
	}
}

func (s service) mount(r route) apix.Route {
	policy := apix.Policy{
		Auth: []apix.AuthClass{r.auth}, Surface: apix.SurfaceAdmin, DataDomain: r.domain,
		Deletion: apix.GateNone, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone,
	}
	if r.method == "POST" {
		policy.MaxBodyBytes = 4096
	}
	switch r.auth {
	case apix.AuthAdminKey, apix.AuthSupportCaller:
		policy.Headers = []string{"X-Support-Ticket", "X-Support-Reason"}
	case apix.AuthNone:
		policy.Surface = apix.SurfaceSharedPublic
		policy.RateLimit = apix.RateLimit{Name: "fair_use_case_status", Subject: apix.SubjectIP,
			Max: 10, Window: time.Minute, Outage: apix.OutageAllow}
	case apix.AuthFirebaseUser:
		policy.Surface = apix.SurfaceFirstPartyApp
		policy.Deletion = apix.GateEnforced
	case apix.AuthAdminKeyUID, apix.AuthDevAPIKey, apix.AuthMCPKey, apix.AuthMCPOAuth, apix.AuthInternalOIDC, apix.AuthSignedToken:
	}
	return apix.Route{Method: r.method, Pattern: r.path, Policy: policy,
		Handle: apix.Typed(r.parse, s.handle(r), func(out apix.Output) apix.Output { return out })}
}

func (r route) parse(in apix.Input) (request, *apix.Error) {
	req, refusal := r.decode(in)
	req.attributes.Route = r.path
	if refusal != nil || r.auth == apix.AuthNone || r.auth == apix.AuthFirebaseUser {
		return req, refusal
	}
	req.ticket, refusal = operatorField(in.Header("X-Support-Ticket"), "X-Support-Ticket", 128, r.aggregate)
	if refusal != nil {
		return req, refusal
	}
	req.reason, refusal = operatorField(in.Header("X-Support-Reason"), "X-Support-Reason", 300, r.aggregate)
	return req, refusal
}

func (s service) handle(r route) handler {
	if r.auth == apix.AuthNone || r.auth == apix.AuthFirebaseUser {
		return r.run
	}
	return func(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
		op, ok := s.ports.Identity.Operator(ctx, call)
		if !ok || op.Actor == "" {
			return apix.Output{}, fault(403, apix.ReasonForbidden, "operator_required")
		}
		if r.content && !op.ActorVerified {
			return apix.Output{}, fault(403, apix.ReasonForbidden, "operator_verification_required")
		}
		if r.auth == apix.AuthAdminKey && !r.content {
			op.ActorVerified = false
		}
		op.Ticket, op.Reason = req.ticket, req.reason
		id, err := s.ports.Audit.Start(ctx, call, AuditStart{Operator: op, Attributes: req.attributes, Target: req.target})
		if err != nil {
			return apix.Output{}, fault(503, reasonAuditUnavailable, "support_audit_unavailable")
		}
		return s.inspect(ctx, call, r, req, id, op)
	}
}
