package appscatalog

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// InstallStore preserves the separate membership and counter operations.
type InstallStore interface {
	AvailableApp(context.Context, apix.Call, string) (map[string]any, error)
	Tester(context.Context, apix.Call) (TesterGrant, error)
	Paid(context.Context, apix.Call, string) (bool, error)
	Membership(context.Context, apix.Call, string, bool) (bool, error)
	CountInstall(context.Context, apix.Call, string, bool) error
}

// ErrSetupURL distinguishes an invalid endpoint from a temporary outage.
var ErrSetupURL = errors.New("invalid app setup endpoint")

// SetupProbe returns the setup service's JSON response on HTTP 200.
type SetupProbe func(context.Context, apix.Call, string) (map[string]any, error)

type installer struct {
	store  InstallStore
	cfg    Config
	probe  SetupProbe
	record func(apix.Input, string)
}

// InstallUnit serves authenticated install and uninstall requests.
func InstallUnit(store InstallStore, cfg Config, probe SetupProbe, record func(apix.Input, string)) apix.Unit {
	p := policy(true, apix.EffectMutation, "X-App-Platform", "X-App-Build", "X-App-Version", "User-Agent")
	p.AuthActivity = apix.AuthWithActivityHooks
	s := installer{store, cfg, probe, record}
	return apix.Unit{Name: "app-installs", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "POST", Pattern: "/v1/apps/enable", Policy: p, Handle: s.change(true)},
		{Method: "POST", Pattern: "/v1/apps/disable", Policy: p, Handle: s.change(false)},
	}}
}

func (s installer) change(enable bool) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		q := query{in: in}
		id, ok := q.last("app_id")
		if !ok {
			return apix.Output{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"query", "app_id"}, Msg: "Field required"})
		}
		if err := s.install(ctx, c, id, enable); err != nil {
			return apix.Output{}, refused(err)
		}
		if s.record != nil {
			op := "disable"
			if enable {
				op = "enable"
			}
			s.record(in, op)
		}
		return apix.Output{Body: map[string]string{"status": "ok"}}, nil
	}
}

func (s installer) install(ctx context.Context, c apix.Call, id string, enable bool) error {
	if !enable {
		removed, err := s.store.Membership(ctx, c, id, false)
		if err != nil {
			return err
		}
		if !removed {
			return notFound()
		}
	}
	row, err := s.store.AvailableApp(ctx, c, id)
	if err != nil {
		return err
	}
	app, ok := BuildApp(row)
	if enable {
		if !ok {
			return notFound()
		}
		if err = s.check(ctx, c, &app); err != nil {
			return err
		}
		var added bool
		added, err = s.store.Membership(ctx, c, id, true)
		if err != nil || !added {
			return err
		}
	}
	if !ok || app.Private || app.owner() == c.Tenant() {
		return nil
	}
	grant, err := s.store.Tester(ctx, c)
	if err != nil || grant.Is {
		return err
	}
	return s.store.CountInstall(ctx, c, id, enable)
}

func disabledDetail(a *App, uid string) string {
	when := ""
	if at := []rune(text(a.DisabledAt)); len(at) > 0 {
		when = " on " + string(at[:min(10, len(at))])
	}
	if a.owner() != uid {
		return "This app was disabled" + when + " because its endpoint stopped responding. Its developer has to re-enable it."
	}
	cause := ""
	if last := text(a.DisabledError); last != "" {
		cause = " Last error: " + last + "."
	}
	return "This app was automatically disabled" + when + " after its webhook endpoint failed for 72 hours." + cause + " Fix the endpoint, then press Re-enable on the app page."
}

func (s installer) check(ctx context.Context, c apix.Call, a *App) error {
	if truthy(a.Disabled) {
		return refusal(400, apix.ReasonInvalidRequest, disabledDetail(a, c.Tenant()))
	}
	if truthy(a.IsPaid) && !s.cfg.reviewer(strings.TrimSpace(c.Tenant())) {
		paid, err := s.store.Paid(ctx, c, a.ID)
		if err != nil {
			return err
		}
		if !paid {
			return refusal(403, apix.ReasonInvalidRequest, "This app requires a paid subscription. Complete the purchase on the app page, then try again.")
		}
	}
	if !a.has("external_integration") {
		return nil
	}
	ext := a.Integration
	if ext == nil {
		return refusal(422, apix.ReasonInvalidRequest, "This app is missing its integration setup configuration. Contact its developer.")
	}
	target := text(ext.SetupCompletedURL)
	if target == "" {
		return nil
	}
	result, err := s.probe(ctx, c, target)
	if errors.Is(err, ErrSetupURL) {
		return refusal(422, apix.ReasonInvalidRequest, "This app has an invalid setup endpoint. Contact its developer.")
	}
	if err != nil {
		return refusal(503, apix.ReasonInvalidRequest, "Unable to verify app setup. Try again, or contact the app developer if this continues.")
	}
	if present(result["is_setup_completed"]) {
		return nil
	}
	if len(ext.AuthSteps) > 0 || text(ext.SetupInstructionsFilePath) != "" {
		return refusal(400, apix.ReasonInvalidRequest, "App setup is not completed. Open the app setup instructions and connect the required account, then try again.")
	}
	return refusal(400, apix.ReasonInvalidRequest, "App setup is not completed. Finish the setup on the developer side, then try again.")
}
