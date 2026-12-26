package taskintegrationsstore

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// OAuthStates shares the ten-minute callback namespace with Python.
type OAuthStates struct{ Redis *redisx.Client }

// Issue publishes a random state only after its owner binding is durable in Redis.
func (s OAuthStates) Issue(ctx context.Context, c apix.Call, key, client, redirect string, at time.Time) (string, error) {
	var buf [32]byte
	rand.Read(buf[:])
	token := base64.RawURLEncoding.EncodeToString(buf[:])
	uid, err := json.Marshal(c.Tenant())
	if err != nil {
		return "", err
	}
	layout := "2006-01-02T15:04:05"
	if at.Nanosecond() != 0 {
		layout += ".000000"
	}
	value := fmt.Sprintf(`{"uid": %s, "app_key": %q, "created_at": %q}`, uid, key, at.UTC().Format(layout+"-07:00"))
	if err = s.Redis.SetEX(ctx, "oauth_state:"+token, value, 10*time.Minute); err != nil {
		return "", err
	}
	return authorizationURL(key, client, redirect, token), nil
}

func authorizationURL(key, client, redirect, state string) string {
	// Python's urllib.parse.quote preserves slashes and uses %20 for spaces.
	quote := func(s string) string { return strings.NewReplacer("%2F", "/", "+", "%20").Replace(url.QueryEscape(s)) }
	switch key {
	case "todoist":
		return "https://todoist.com/oauth/authorize?client_id=" + client + "&scope=data:read_write&state=" + state + "&redirect_uri=" + redirect
	case "asana":
		scopes := "tasks:read tasks:write workspaces:read projects:read users:read"
		return "https://app.asana.com/-/oauth_authorize?client_id=" + client + "&redirect_uri=" + quote(redirect) + "&response_type=code&state=" + state + "&scope=" + quote(scopes)
	case "google_tasks":
		return "https://accounts.google.com/o/oauth2/v2/auth?client_id=" + client + "&redirect_uri=" + quote(redirect) + "&response_type=code&scope=" + quote("https://www.googleapis.com/auth/tasks") + "&access_type=offline&prompt=consent&state=" + state
	default:
		return "https://app.clickup.com/api?client_id=" + client + "&redirect_uri=" + quote(redirect) + "&state=" + state
	}
}
