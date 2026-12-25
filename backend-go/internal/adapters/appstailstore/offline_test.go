package appstailstore_test

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type offline struct{}

func (offline) notify(context.Context, apix.Call, string, string, string) error { return nil }
func (offline) Anonymous(_ context.Context, _ apix.Call, uid, token string) bool {
	return uid == "source" && token == "proof"
}
func (offline) Federated(_ context.Context, c apix.Call) (bool, error) {
	return c.Tenant() != "fixture-anon", nil
}
func (offline) Migrated(context.Context, apix.Call, string) error { return nil }
func (offline) Profile(_ context.Context, _ apix.Call, handle string) (map[string]any, error) {
	return data{"name": "Maker", "profile": handle, "avatar": "offline", "desc": "bio"}, nil
}
func (offline) Tweet(_ context.Context, _ apix.Call, name, handle string) (string, bool, error) {
	return "tweet", name == "maker" && handle == "maker", nil
}
func (offline) Memories(context.Context, apix.Call, string, string) error { return nil }
func (offline) Persona(context.Context, apix.Call, string, string) (string, error) {
	return "prompt", nil
}
func (offline) Thumbnail(_ context.Context, _ apix.Call, _ string, b []byte) (string, error) {
	if string(b) != "image" {
		return "", errors.New("unexpected upload")
	}
	return "offline-image", nil
}
func (offline) Audio(context.Context, apix.Call, string, map[string]any) (map[string]any, error) {
	return data{"audio_files": []string{}}, nil
}
func (offline) Verify(purpose, id, conv, header string, now time.Time) (appstail.Grant, *apix.Error) {
	if header != "Bearer grant" || id != "a" || (purpose == "audio" && conv != "c") {
		return appstail.Grant{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated}
	}
	return appstail.Grant{UID: actor, Nonce: "one", Binding: "setup", Expires: now.Add(time.Minute)}, nil
}
func (offline) Matches(_ string, binding string, ext map[string]any) bool {
	return ext["app_home_url"] == binding
}
func (offline) Connection(context.Context, apix.Call) (string, error) {
	return "offline-connection", nil
}
func (offline) Discover(_ context.Context, _ apix.Call, server string) (appstail.Provider, error) {
	if server == "unsupported" {
		return appstail.Provider{Authorization: "authorize"}, nil
	}
	if server == "oauth" {
		return appstail.Provider{Authorization: "authorize", Registration: "register", Token: "token"}, nil
	}
	return appstail.Provider{}, nil
}
func (offline) Register(context.Context, apix.Call, appstail.Provider, string) (string, string, error) {
	return "client", "private", nil
}
func (offline) Authorize(_ context.Context, _ apix.Call, _ appstail.Provider, _, _, state string) (string, string, error) {
	return state, "verifier-" + state, nil
}
func (offline) Exchange(context.Context, apix.Call, map[string]any, string) (map[string]any, error) {
	return data{"access_token": "fresh", "expires_in": 100}, nil
}
func (offline) Refresh(context.Context, apix.Call, map[string]any) (map[string]any, error) {
	return data{"access_token": "fresh"}, nil
}
func (offline) Tools(_ context.Context, _ apix.Call, server, token string) ([]map[string]any, error) {
	if server == "empty" {
		return []map[string]any{}, nil
	}
	if server == "restricted" || token == "expired" {
		return nil, appstail.ErrAuthentication
	}
	return []map[string]any{{"endpoint": server, "name": "<tool>", "parameters": data{"type": "object"}}}, nil
}

func (offline) Account(_ context.Context, c apix.Call) (map[string]any, error) {
	if c.Tenant() == "fixture-missing" {
		return nil, errors.New("account unavailable")
	}
	return data{"display_name": "Tester", "email": "fixture@example.invalid"}, nil
}
