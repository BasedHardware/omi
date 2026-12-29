package taskintegrationsstore

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"net/url"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// GoogleState uses the same Redis binding as task OAuth, with Google's
// calendar and contacts scope bundle from integrations_registry.py.
type GoogleState struct{ Redis *redisx.Client }

// Issue binds a random nonce before returning the ordered Google consent URL.
func (s GoogleState) Issue(ctx context.Context, c apix.Call, key, client, redirect string, at time.Time) (string, error) {
	if err := c.Err(); err != nil {
		return "", err
	}
	var buf [32]byte
	rand.Read(buf[:])
	token := base64.RawURLEncoding.EncodeToString(buf[:])
	uid, err := ownerJSON(c.Tenant())
	if err != nil {
		return "", err
	}
	layout := "2006-01-02T15:04:05"
	if at.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	value := fmt.Sprintf(`{"uid": %s, "app_key": %q, "created_at": %q}`, uid, key, at.UTC().Format(layout+"-07:00"))
	if err = s.Redis.SetEX(ctx, "oauth_state:"+token, value, 10*time.Minute); err != nil {
		return "", err
	}
	const scopes = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/contacts.readonly https://www.googleapis.com/auth/contacts.other.readonly"
	return "https://accounts.google.com/o/oauth2/v2/auth?client_id=" + url.QueryEscape(client) + "&redirect_uri=" + url.QueryEscape(redirect) + "&state=" + token + "&response_type=code&access_type=offline&prompt=consent&scope=" + url.QueryEscape(scopes), nil
}
