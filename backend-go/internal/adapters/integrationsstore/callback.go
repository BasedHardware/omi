package integrationsstore

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Google redeems the same provider-bound state issued at consent.
type Google struct {
	Docs                 *docstore.Store
	Redis                *redisx.Client
	Clock                clock.Clock
	Transport            http.RoundTripper
	Base, Client, Secret string
}

// The request only acts for the owner in the single-use Redis record.
type callbackOwner struct {
	docstore.Live
	uid string
}

func (o callbackOwner) Tenant() string { return o.uid }

// Redeem returns false if the request did not establish a valid state.
func (g Google) Redeem(ctx context.Context, c apix.Call, state, code string) (bool, error) {
	if err := c.Err(); err != nil {
		return false, err
	}
	ctx, c, cancel := apix.ProviderCall(ctx, c)
	defer cancel()
	raw, ok, err := g.Redis.GetDel(ctx, "oauth_state:"+state)
	if err != nil || !ok {
		return false, err
	}
	var record map[string]any
	// Python treats unparseable state as expired.
	parsed := json.Unmarshal([]byte(raw), &record) == nil
	if !parsed || record["app_key"] != "google_calendar" {
		return false, nil
	}
	uid, valid := record["uid"].(string)
	if !valid || uid == "" {
		return false, nil
	}
	ref, err := docstore.Doc("users", uid, "integrations", "google_calendar")
	if err != nil {
		return false, err
	}
	fields, err := g.exchange(ctx, code)
	if err != nil {
		return true, err
	}
	fields["updated_at"] = g.Clock.Now().UTC().Truncate(time.Microsecond)
	owner := callbackOwner{c, uid}
	return true, g.Docs.Fenced(ctx, owner, owner.uid, func(tx *docstore.Tx) error {
		return writeConnection(tx, ref, fields, fields)
	})
}

func (g Google) exchange(ctx context.Context, code string) (map[string]any, error) {
	redirect := strings.TrimRight(g.Base, "/") + "/v2/integrations/google-calendar/callback"
	form := "code=" + url.QueryEscape(code) + "&client_id=" + url.QueryEscape(g.Client) + "&client_secret=" + url.QueryEscape(g.Secret) + "&redirect_uri=" + url.QueryEscape(redirect) + "&grant_type=authorization_code"
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://oauth2.googleapis.com/token", strings.NewReader(form))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	client := http.Client{Transport: g.Transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}

	if resp.StatusCode != http.StatusOK {
		return nil, errors.Join(errors.New("provider refused authorization"), resp.Body.Close())
	}
	const limit = 1 << 20
	body, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	err = errors.Join(err, resp.Body.Close())
	var token struct {
		Access  string `json:"access_token"`
		Refresh string `json:"refresh_token"`
		Scope   string `json:"scope"`
	}
	if err != nil || len(body) > limit || json.Unmarshal(body, &token) != nil || token.Access == "" {
		return nil, errors.New("invalid provider response")
	}
	fields := map[string]any{"connected": true, "access_token": token.Access, "granted_scopes": strings.Fields(token.Scope)}
	if token.Refresh != "" {
		fields["refresh_token"] = token.Refresh
	}
	return fields, nil
}
