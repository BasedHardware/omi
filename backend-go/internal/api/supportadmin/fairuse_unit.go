package supportadmin

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// FairUseConfig mirrors the metered transcription defaults.
func FairUseConfig() Config {
	return Config{DecayEnabled: true, QuietPeriod: 7 * 24 * time.Hour, DailyMS: 7200000, ThreeDayMS: 28800000, WeeklyMS: 36000000, DGBudgetMS: 1800000}
}

// FairUseAdmin delegates the comparison and audit to the shared key verifier.
// FastAPI validates required headers and query parameters together.
type FairUseAdmin struct{ apix.Authenticator }

// Authenticate requires the dashboard header on the two admin routes.
func (a FairUseAdmin) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	if !strings.HasPrefix(in.URLPath, "/v1/admin/fair-use/") {
		return a.Authenticator.Authenticate(ctx, class, in)
	}
	values := in.HeaderValues("X-Admin-Key")
	if len(values) == 0 {
		problems := []issue{{Type: "missing", Loc: []any{"header", "X-Admin-Key"}, Msg: "Field required"}}
		if in.URLPath == "/v1/admin/fair-use/flagged" {
			if _, err := queryLimit(in, 50, 200, true); err != nil {
				if more, ok := err.Detail.([]issue); ok {
					problems = append(problems, more...)
				}
			}
		}
		return apix.Principal{}, fault(422, apix.ReasonInvalidRequest, problems)
	}
	if len(values) == 1 && values[0] != "" {
		if p, err := a.Authenticator.Authenticate(ctx, class, in); err == nil {
			p.Scopes = []string{"X-Admin-Key"}
			return p, nil
		}
	}
	return apix.Principal{}, fault(403, apix.ReasonForbidden, "Invalid admin key")
}

// FairReads serves a single primary plane. Status applies the expiry patch
// to the same snapshot it returns and reports a committed stage transition.
type FairReads interface {
	Status(context.Context, apix.Call, func(FairState) map[string]any) (FairState, bool, error)
	Flagged(context.Context, apix.Call, string, int) ([]map[string]any, error)
	LookupCase(context.Context, apix.Call, string) (CaseLocator, map[string]any, error)
}

// FairObservation describes the pre-expiry snapshot and its committed transition.
type FairObservation struct {
	From, To                   string
	DwellSeconds               float64
	HasDwell, Decay, Malformed bool
}

func fairObservation(row FairState, now time.Time, decay bool) FairObservation {
	o := FairObservation{From: stage(row), Decay: decay}
	for _, key := range []string{"stage_entered_at", "last_violation_at", "updated_at"} {
		if entered := storedTime(row.Fields[key]); entered != nil {
			o.DwellSeconds = max(0, now.Sub(*entered).Seconds())
			o.HasDwell = true
			break
		}
	}
	// A legacy warning derives its deadline from last_violation_at or now.
	o.Malformed = (o.From == "restrict" || o.From == "throttle") && storedTime(row.Fields[o.From+"_until"]) == nil
	return o
}

// FairUseUnit registers the dashboard reads and signed-in status.
func FairUseUnit(cfg Config, p Ports, reads FairReads) apix.Unit {
	s := service{cfg: cfg, ports: p}
	admin := apix.Policy{Auth: []apix.AuthClass{apix.AuthAdminKey}, Effect: apix.EffectPureRead, Deletion: apix.GateNone, Surface: apix.SurfaceAdmin, DataDomain: apix.DomainBilling, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone}
	user := admin
	user.Auth = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}
	user.AuthActivity = apix.AuthWithActivityHooks
	user.Surface = apix.SurfaceFirstPartyApp
	user.Deletion = apix.GateEnforced
	user.Effect = apix.EffectMutation
	identity := func(out apix.Output) apix.Output { return out }
	dashboard := func(path string, run handler) apix.Route {
		decode := func(in apix.Input) (request, *apix.Error) {
			q := request{attributes: Attributes{CaseRef: in.Path("case_ref"), Stage: query(in, "stage")}}
			if path == "/v1/admin/fair-use/flagged" {
				limit, err := queryLimit(in, 50, 200, true)
				q.limit = limit
				return q, err
			}
			return q, nil
		}
		return apix.Route{Method: "GET", Pattern: path, Policy: admin, Handle: apix.Typed(decode, func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			if c.Principal().Class != apix.AuthAdminKey || !slices.Contains(c.Principal().Scopes, "X-Admin-Key") {
				return apix.Output{}, fault(403, apix.ReasonForbidden, "Invalid admin key")
			}
			return run(ctx, c, q)
		}, identity)}
	}
	return apix.Unit{Name: "fair-use", Reasons: []apix.Reason{reasonNotFound, reasonUnavailable, reasonCache}, Routes: []apix.Route{
		dashboard("/v1/admin/fair-use/case/{case_ref}", func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			ref := q.attributes.CaseRef
			loc, event, err := reads.LookupCase(ctx, c, ref)
			if err != nil {
				return apix.Output{}, readError(err, "Case "+ref+" not found")
			}
			body := fairEventFields(event)
			body["uid"], body["event_id"] = loc.Owner, loc.EventID
			return output(body)
		}),
		dashboard("/v1/admin/fair-use/flagged", func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			rows, err := reads.Flagged(ctx, c, q.attributes.Stage, q.limit)
			if err != nil {
				return apix.Output{}, unavailable("Fair-use state unavailable")
			}
			return s.flaggedOutput(rows)
		}),
		{Method: "GET", Pattern: "/v1/fair-use/status", Policy: user, Handle: apix.Typed(emptyRequest, s.readStatus(reads), identity)},
	}}
}

func (s service) readStatus(reads FairReads) handler {
	p, cfg := s.ports, s.cfg
	return func(ctx context.Context, c apix.Call, _ request) (apix.Output, error) {
		uid, ok := ParseTarget(c.Tenant())
		if !ok {
			return apix.Output{}, invalid("Invalid target uid")
		}
		now := p.Clock.Now().UTC()
		var observation FairObservation
		state, changed, err := reads.Status(ctx, c, func(row FairState) map[string]any {
			// The transaction may retry. Emit once, from the winning snapshot.
			observation = fairObservation(row, now, cfg.DecayEnabled)
			return expiryPatch(row, now, cfg)
		})
		if err != nil {
			return apix.Output{}, unavailable("Fair-use state unavailable")
		}
		var reason apix.Reason
		if changed {
			reason = s.invalidate(ctx, c, uid)
			observation.To = stage(state)
		}
		if p.ObserveFair != nil && state.Fields != nil {
			p.ObserveFair(observation)
		}
		if invalidField(state.Fields, "stage") || invalidField(state.Fields, "last_case_ref") {
			return invalidFairResponse()
		}
		return apix.Output{Reason: reason, Body: s.statusBody(ctx, c, uid, state, textField(state.Fields, "last_case_ref"), p.Meter.Speech(ctx, c, uid))}, nil
	}
}
