package taskintegrationsstore

import (
	"context"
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
func (s Providers) Directory(ctx context.Context, c apix.Call, provider, kind, id string) ([]taskintegrations.Document, error) {
	name := providerName(provider)
	data, err := s.connection(ctx, c, provider)
	if err != nil {
		return nil, err
	}
	if len(data) == 0 {
		return nil, directoryFailure(404, name+" integration not found")
	}
	if err = s.prepare(ctx, c, provider, data); err != nil {
		return nil, err
	}
	if !pyvalue.WithBytes(data["connected"]) {
		return nil, directoryFailure(401, name+" token refresh failed. Please reconnect.")
	}
	if !pyvalue.WithBytes(data["access_token"]) {
		return nil, directoryFailure(401, name+" not authenticated")
	}
	if provider == "clickup" {
		return s.clickup(ctx, c, data, kind, id)
	}
	return s.pages(ctx, c, data, kind, id)
}

func (s Providers) needsRefresh(data directoryRow) bool {
	if !pyvalue.WithBytes(data["expires_at"]) {
		return pyvalue.WithBytes(data["refresh_token"])
	}
	at, aware, ok := parseTaskDate(taskintegrations.String(data, "expires_at"))
	return !ok || !aware || !s.Clock.Now().Add(5*time.Minute).Before(at)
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
		if err := s.update(ctx, c, key, data, directoryRow{"connected": false}); err != nil {
			return err
		}
		return directoryFailure(401, "No refresh token available for "+name)
	}
	if client == "" || secret == "" {
		return directoryFailure(500, name+" not configured")
	}
	form := "grant_type=refresh_token&client_id=" + url.QueryEscape(client) + "&client_secret=" + url.QueryEscape(secret) + "&refresh_token=" + url.QueryEscape(refresh)
	if key == "google_tasks" {
		form = strings.TrimPrefix(form, "grant_type=refresh_token&") + "&grant_type=refresh_token"
	}
	ctx, c, cancel := apix.ProviderCall(ctx, c)
	defer cancel()
	code, result, err := s.request(ctx, c, path, "", form)
	if err != nil && (code == 0 || code == 200) {
		return directoryFailure(500, "Failed to refresh "+name+" token due to an internal error")
	}
	return s.finishRefresh(ctx, c, key, name, data, code, result)
}

func (s Providers) finishRefresh(ctx context.Context, c apix.Call, key, name string, data directoryRow, code int, result directoryRow) error {
	if code == 400 {
		text := strings.ToLower(taskintegrations.String(result, "error") + " " + taskintegrations.String(result, "error_description"))
		if strings.Contains(text, "invalid_grant") || strings.Contains(text, "invalid_refresh_token") {
			if err := s.update(ctx, c, key, data, directoryRow{"connected": false}); err != nil {
				return err
			}
			if data["connected"] != false {
				return nil
			}
		}
	}
	if code != 200 || !pyvalue.WithNumber(result["access_token"]) {
		return directoryFailure(401, "Failed to refresh "+name+" token")
	}
	fields := oauth.Rotation(s.Clock, result)
	if fields == nil {
		return directoryFailure(500, "Failed to refresh "+name+" token due to an internal error")
	}
	return s.update(ctx, c, key, data, fields)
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
	if code == 401 {
		if _, e := s.save(ctx, c, "asana", data, directoryRow{"connected": false}); e != nil {
			return nil, e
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
	invalid := false
	for {
		body, err := s.page(ctx, c, data, kind, next)
		if err != nil {
			return nil, err
		}
		rows, bad, err := pageRows(kind, body)
		if err != nil {
			return nil, err
		}
		result = append(result, rows...)
		invalid = invalid || bad
		if kind == "workspaces" || !pyvalue.WithNumber(body["next_page"]) {
			if invalid {
				return nil, invalidDirectory()
			}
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

// FastAPI validates the accumulated rows only after fetching all pages.
func pageRows(kind string, body directoryRow) ([]directoryRow, bool, error) {
	raw, present := body["data"]
	if !present {
		return nil, false, nil
	}
	items, ok := raw.([]any)
	if !ok {
		if kind != "projects" {
			return nil, false, invalidDirectory()
		}
		switch v := raw.(type) {
		case string:
			return nil, v != "", nil
		case directoryRow:
			return nil, len(v) > 0, nil
		default:
			return nil, false, directoryFailure(500, "Failed to fetch Asana projects due to an internal error")
		}
	}
	rows := make([]directoryRow, len(items))
	for i, item := range items {
		row, valid := item.(directoryRow)
		if !valid {
			return nil, true, nil
		}
		rows[i] = row
	}
	return rows, false, nil
}
