package integrations

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// OAuthState persists the nonce consumed by the Google callback.
type OAuthState interface {
	Issue(context.Context, apix.Call, string, string, string, time.Time) (string, error)
}

// URLUnit starts consent. Gmail remains pending in integrations_registry.py.
func URLUnit(store OAuthState, c clock.Clock, base, client string) apix.Unit {
	p := userPolicy()
	p.Effect = apix.EffectMutation
	handler := func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		key := in.Path("app_key")
		switch {
		case key == "gmail":
			return apix.Output{}, &apix.Error{Status: 409, Reason: apix.ReasonInvalidRequest, Detail: "integration_not_available"}
		case base == "":
			return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Detail: "BASE_API_URL not configured"}
		case !googleProvider(key):
			return apix.Output{}, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Unsupported integration: " + key}
		}
		redirect := strings.TrimRight(base, "/") + "/v2/integrations/google-calendar/callback"
		target, err := store.Issue(ctx, call, "google_calendar", client, redirect, c.Now())
		if err != nil {
			return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Detail: "Failed to initialize OAuth flow: " + err.Error()}
		}
		if client == "" {
			return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Detail: "Google Calendar not configured - GOOGLE_CLIENT_ID missing"}
		}
		return apix.Output{Body: map[string]string{"auth_url": target}}, nil
	}
	return apix.Unit{Name: "integration-url", Reasons: []apix.Reason{ReadFailed}, Routes: []apix.Route{{Method: "GET", Pattern: "/v1/integrations/{app_key}/oauth-url", Policy: p, Handle: handler}}}
}
