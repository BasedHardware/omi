package integrations

import (
	"context"
	"encoding/base64"

	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// OAuthState persists the nonce consumed by the Google callback.
type OAuthState interface {
	GoogleURL(client, redirect, state, scopes string) string
	Remember(context.Context, apix.Call, string, time.Time) error
}

func googleProvider(key string) bool {
	switch strings.ReplaceAll(strings.ToLower(strings.TrimSpace(key)), "-", "_") {
	case "google_calendar", "calendar", "gmail", "google_mail", "email", "contacts", "google_contacts":
		return true
	}
	return false
}

const consentScopes = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/contacts.readonly https://www.googleapis.com/auth/contacts.other.readonly"

// URLUnit starts consent. Gmail remains pending in integrations_registry.py.
func URLUnit(store OAuthState, c clock.Clock, random func([]byte) (int, error), base, client string) apix.Unit {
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
		var buf [32]byte
		if n, err := random(buf[:]); err != nil || n != len(buf) {
			return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Detail: "Failed to initialize OAuth flow"}
		}
		state := base64.RawURLEncoding.EncodeToString(buf[:])
		if err := store.Remember(ctx, call, state, c.Now()); err != nil {
			return apix.Output{}, err
		}
		if client == "" {
			return apix.Output{}, &apix.Error{Status: 500, Reason: ReadFailed, Detail: "Google Calendar not configured - GOOGLE_CLIENT_ID missing"}
		}
		redirect := strings.TrimRight(base, "/") + "/v2/integrations/google-calendar/callback"
		target := store.GoogleURL(client, redirect, state, consentScopes)
		return apix.Output{Body: map[string]string{"auth_url": target}}, nil
	}
	return apix.Unit{Name: "integration-url", Reasons: []apix.Reason{ReadFailed}, Routes: []apix.Route{{Method: "GET", Pattern: "/v1/integrations/{app_key}/oauth-url", Policy: p, Handle: handler}}}
}
