package supportadmin

import (
	"context"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// FairUseConfig mirrors the metered transcription profile and the Python router defaults.
func FairUseConfig() Config {
	return Config{DecayEnabled: true, QuietPeriod: 7 * 24 * time.Hour, DailyMS: 7200000, ThreeDayMS: 28800000, WeeklyMS: 36000000, DGBudgetMS: 1800000}
}

// FairUseUnit uses the audited X-Admin-Key principal for dashboard reads.
// The two status GETs can persist an expired stage.
func FairUseUnit(cfg Config, p Ports) apix.Unit {
	s := service{cfg: cfg, ports: p}
	u := apix.Unit{Name: "fair-use", Reasons: []apix.Reason{reasonNotFound, reasonUnavailable}}
	for _, r := range s.fairAdminRoutes() {
		a := s.mount(r)
		a.Policy.Headers = nil
		a.Policy.Effect = apix.EffectPureRead
		a.Handle = apix.Typed(r.decode, func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			if c.Principal().Class != apix.AuthAdminKey || !slices.Contains(c.Principal().Scopes, "X-Admin-Key") {
				return apix.Output{}, fault(403, apix.ReasonForbidden, "Invalid admin key")
			}
			q.attributes.Route = r.path
			if err := s.resolve(ctx, c, &q); err != nil {
				return apix.Output{}, err
			}
			return r.run(ctx, c, q)
		}, func(o apix.Output) apix.Output { return o })
		u.Routes = append(u.Routes, a)
	}
	for _, r := range s.fairStatusRoutes() {
		a := s.mount(r)
		if r.auth == apix.AuthNone {
			a.Policy.RateLimit.Subject = apix.SubjectCustom
		}
		if r.auth == apix.AuthFirebaseUser {
			a.Policy.Auth = append(a.Policy.Auth, apix.AuthAdminKeyUID)
			a.Policy.AuthActivity = apix.AuthWithActivityHooks
		}
		u.Routes = append(u.Routes, a)
	}
	return u
}

// MissingFairUseKey includes independent query validation failures in FastAPI order.
func MissingFairUseKey(in apix.Input) *apix.Error {
	problems := []issue{{Type: "missing", Loc: []any{"header", "X-Admin-Key"}, Msg: "Field required"}}
	if in.URLPath == "/v1/admin/fair-use/flagged" {
		if _, err := decodeFlagged(in); err != nil {
			if more, ok := err.Detail.([]issue); ok {
				problems = append(problems, more...)
			}
		}
	}
	return fault(422, apix.ReasonInvalidRequest, problems)
}
