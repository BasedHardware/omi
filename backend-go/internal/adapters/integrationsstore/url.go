package integrationsstore

import (
	"context"
	"encoding/json"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

// States shares the Python callback's Redis namespace and ten minute expiry.
type States struct {
	Docs  *docstore.Store
	Redis *redisx.Client
}

// Remember stores the canonical provider even for a capability alias.
func (s States) Remember(ctx context.Context, call apix.Call, state string, now time.Time) error {
	uid := call.Tenant()
	if err := s.Docs.Fenced(ctx, call, uid, func(*docstore.Tx) error { return nil }); err != nil {
		return failedRead(err)
	}
	layout := "2006-01-02T15:04:05-07:00"
	if now.Nanosecond()/1000 != 0 {
		layout = "2006-01-02T15:04:05.000000-07:00"
	}
	value, err := json.Marshal(map[string]string{"uid": uid, "app_key": "google_calendar", "created_at": now.UTC().Format(layout)})
	if err != nil {
		return internalReadError()
	}
	if err = s.Redis.SetEX(ctx, "oauth_state:"+state, string(value), 10*time.Minute); err != nil {
		return internalReadError()
	}
	return nil
}

// GoogleURL preserves the field order of the provider's consent query.
func (States) GoogleURL(client, redirect, state, scopes string) string {
	return "https://accounts.google.com/o/oauth2/v2/auth?" + safehttp.AppendQueryParams("",
		safehttp.QueryParam{Name: "client_id", Value: client},
		safehttp.QueryParam{Name: "redirect_uri", Value: redirect},
		safehttp.QueryParam{Name: "state", Value: state},
		safehttp.QueryParam{Name: "response_type", Value: "code"},
		safehttp.QueryParam{Name: "access_type", Value: "offline"},
		safehttp.QueryParam{Name: "prompt", Value: "consent"},
		safehttp.QueryParam{Name: "scope", Value: scopes})
}
