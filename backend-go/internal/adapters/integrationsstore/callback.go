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
)

// Google redeems the same provider-bound state issued by Remember.
type Google struct {
	States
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
	raw, ok, err := g.Redis.GetDel(ctx, "oauth_state:"+state)
	if err != nil || !ok {
		return false, err
	}
	var record struct {
		UID      string `json:"uid"`
		Provider string `json:"app_key"`
	}
	if decodeErr := json.Unmarshal([]byte(raw), &record); decodeErr != nil || record.Provider != "google_calendar" || record.UID == "" {
		return false, decodeErr
	}
	ref, err := docstore.Doc("users", record.UID, "integrations", record.Provider)
	if err != nil {
		return false, err
	}
	fields, err := g.exchange(ctx, code)
	if err != nil {
		return true, err
	}
	fields["updated_at"] = g.Clock.Now().UTC().Truncate(time.Microsecond)
	owner := callbackOwner{c, record.UID}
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
