package taskintegrationsstore

import (
	"context"

	"maps"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Providers shares the OAuth refresh rules between directory reads and task creation.
type Providers struct {
	Store                  *Store
	Client                 *http.Client
	Clock                  clock.Clock
	ClientID, ClientSecret string
	GoogleID, GoogleSecret string
}

// Directory loads app selections without forwarding provider error bodies.
func (s Providers) Directory(ctx context.Context, c apix.Call, kind, id string) ([]taskintegrations.Document, error) {
	data, err := readTenant(ctx, c, s.Store.docs, func(o tenantReader) (directoryRow, error) { return o.get(integrations, "asana") })
	if err != nil {
		return nil, err
	}
	if len(data) == 0 {
		return nil, directoryFailure(404, "Asana integration not found")
	}
	if err = s.prepare(ctx, c, "asana", data); err != nil {
		return nil, err
	}
	if !pyvalue.WithBytes(data["connected"]) {
		return nil, directoryFailure(401, "Asana token refresh failed. Please reconnect.")
	}
	if !pyvalue.WithBytes(data["access_token"]) {
		return nil, directoryFailure(401, "Asana not authenticated")
	}
	return s.pages(ctx, c, data, kind, id)
}

func (s Providers) needsRefresh(data directoryRow) bool {
	if !pyvalue.WithBytes(data["expires_at"]) {
		return pyvalue.WithBytes(data["refresh_token"])
	}
	at, err := time.Parse(time.RFC3339Nano, taskintegrations.String(data, "expires_at"))
	return err != nil || !s.Clock.Now().Add(5*time.Minute).Before(at)
}

func (s Providers) update(ctx context.Context, c apix.Call, key string, data, patch directoryRow) error {
	err := s.Store.SaveConnection(ctx, c, key, patch, s.Clock.Now().UTC().Truncate(time.Microsecond))
	if err == nil {
		maps.Copy(data, patch)
	}
	return err
}

func (s Providers) request(ctx context.Context, c apix.Call, path, token, form string) (int, directoryRow, error) {
	target := "https://app.asana.com"
	if path == "/token" {
		target = "https://oauth2.googleapis.com"
	}
	if form != "" {
		return oauth.Do(ctx, c, s.Client, http.MethodPost, target+path, "", "application/x-www-form-urlencoded", strings.NewReader(form))
	}
	return oauth.Do(ctx, c, s.Client, http.MethodGet, target+path, "Bearer "+token, "", nil)
}

func (s Providers) refresh(ctx context.Context, c apix.Call, key string, data directoryRow) error {
	name, path := "Asana", "/-/oauth_token"
	client, secret := s.ClientID, s.ClientSecret
	if key == "google_tasks" {
		name, client, secret, path = "Google Tasks", s.GoogleID, s.GoogleSecret, "/token"
	}
	refresh := taskintegrations.String(data, "refresh_token")
	if refresh == "" {
		return directoryFailure(401, "No refresh token available for "+name)
	}
	if client == "" || secret == "" {
		return directoryFailure(500, name+" not configured")
	}
	form := "grant_type=refresh_token&client_id=" + url.QueryEscape(client) + "&client_secret=" + url.QueryEscape(secret) + "&refresh_token=" + url.QueryEscape(refresh)
	if key == "google_tasks" {
		form = strings.TrimPrefix(form, "grant_type=refresh_token&") + "&grant_type=refresh_token"
	}
	code, result, err := s.request(ctx, c, path, "", form)
	if err != nil && (code == 0 || code == 200) {
		return directoryFailure(500, "Failed to refresh "+name+" token due to an internal error")
	}
	if code == 400 {
		text := strings.ToLower(taskintegrations.String(result, "error") + " " + taskintegrations.String(result, "error_description"))
		if strings.Contains(text, "invalid_grant") || strings.Contains(text, "invalid_refresh_token") {
			if err = s.update(ctx, c, key, data, directoryRow{"connected": false}); err != nil {
				return err
			}
		}
	}
	if code != 200 || !pyvalue.WithBytes(result["access_token"]) {
		return directoryFailure(401, "Failed to refresh "+name+" token")
	}
	return s.update(ctx, c, key, data, oauth.Rotation(s.Clock, result))
}

func (s Providers) page(ctx context.Context, c apix.Call, data directoryRow, kind, path string) (directoryRow, error) {
	code, body, err := s.request(ctx, c, path, taskintegrations.String(data, "access_token"), "")
	if code == 401 {
		if e := s.refresh(ctx, c, "asana", data); e != nil {
			return nil, directoryFailure(401, "Asana authentication expired. Please reconnect.")
		}
		code, body, err = s.request(ctx, c, path, taskintegrations.String(data, "access_token"), "")
		if code == 0 {
			return nil, directoryFailure(401, "Asana authentication expired. Please reconnect.")
		}
	}
	if code != 0 && code != 200 {
		return nil, directoryFailure(code, "Failed to fetch Asana "+kind)
	}
	if err != nil || body == nil {
		return nil, directoryFailure(500, "Failed to fetch Asana "+kind+" due to an internal error")
	}
	return body, nil
}

func (s Providers) pages(ctx context.Context, c apix.Call, data directoryRow, kind, id string) ([]directoryRow, error) {
	path := "/api/1.0/" + kind
	if kind == "projects" {
		path += "?workspace=" + url.QueryEscape(id) + "&archived=false&opt_fields=name%2Cgid%2Cowner&limit=100"
	}
	next := path
	seen := map[string]bool{}
	result := []directoryRow{}
	for {
		body, err := s.page(ctx, c, data, kind, next)
		if err != nil {
			return nil, err
		}
		result, err = appendPage(result, body)
		if err != nil {
			return nil, err
		}
		if kind == "workspaces" || !pyvalue.WithBytes(body["next_page"]) {
			return result, nil
		}
		page, ok := body["next_page"].(directoryRow)
		if !ok {
			return nil, directoryFailure(500, "Failed to fetch Asana projects due to an internal error")
		}
		offset := taskintegrations.String(page, "offset")
		if offset == "" || seen[offset] {
			return nil, directoryFailure(502, "Invalid Asana project pagination cursor")
		}
		seen[offset] = true
		next = path + "&offset=" + url.QueryEscape(offset)
	}
}

func appendPage(result []directoryRow, body directoryRow) ([]directoryRow, error) {
	if raw, present := body["data"]; present {
		rows, ok := raw.([]any)
		if !ok {
			return nil, invalidDirectory()
		}
		for _, v := range rows {
			row, ok := v.(directoryRow)
			if !ok {
				return nil, invalidDirectory()
			}
			result = append(result, row)
		}
	}
	return result, nil
}
