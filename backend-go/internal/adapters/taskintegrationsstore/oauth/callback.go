// Package oauth handles provider state and fenced grant persistence.
package oauth

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Callbacks uses the same Redis database as OAuthStates.
type Callbacks struct {
	Docs                                                        *docstore.Store
	Client                                                      *http.Client
	Clock                                                       clock.Clock
	ClientID, ClientSecret, GoogleID, GoogleSecret              string
	Redis                                                       *redisx.Client
	BaseURL, TodoistID, TodoistSecret, ClickUpID, ClickUpSecret string
}

type callbackOwner struct {
	docstore.Live
	uid string
}

func (o callbackOwner) Tenant() string { return o.uid }

func (s Callbacks) exchangeRequest(key, code string) (string, string, bool) {
	id, secret := s.ClientID, s.ClientSecret
	endpoint := "https://app.asana.com/-/oauth_token"
	switch key {
	case "todoist":
		id, secret = s.TodoistID, s.TodoistSecret
		endpoint = "https://todoist.com/oauth/access_token"
	case "clickup":
		id, secret = s.ClickUpID, s.ClickUpSecret
		endpoint = "https://api.clickup.com/api/v2/oauth/token"
	case "google_tasks":
		id, secret = s.GoogleID, s.GoogleSecret
		endpoint = "https://oauth2.googleapis.com/token"
	}
	if id == "" || secret == "" || ((key == "asana" || key == "google_tasks") && s.BaseURL == "") {
		return "", "", false
	}
	pair := "client_id=" + url.QueryEscape(id) + "&client_secret=" + url.QueryEscape(secret)
	grant := "code=" + url.QueryEscape(code)
	redirect := "redirect_uri=" + url.QueryEscape(strings.TrimRight(s.BaseURL, "/")+"/v2/integrations/"+strings.ReplaceAll(key, "_", "-")+"/callback")
	switch key {
	case "asana":
		return endpoint, "grant_type=authorization_code&" + pair + "&" + redirect + "&" + grant, true
	case "google_tasks":
		return endpoint, grant + "&" + pair + "&" + redirect + "&grant_type=authorization_code", true
	case "clickup":
		return endpoint + "?" + pair + "&" + grant, "", true
	default:
		return endpoint, pair + "&" + grant, true
	}
}

// Exchange derives the owner exclusively from the consumed state.
func (s Callbacks) Exchange(ctx context.Context, c apix.Call, key, code, state string) (string, error) {
	endpoint, form, configured := s.exchangeRequest(key, code)
	if !configured {
		return "config_error", nil
	}
	if code == "" || state == "" {
		return "missing_code", nil
	}
	if err := c.Err(); err != nil {
		return "", err
	}
	raw, ok, err := s.Redis.GetDel(ctx, "oauth_state:"+state)
	if err != nil {
		return "", err
	}
	if !ok {
		return "invalid_state", nil
	}
	return s.complete(ctx, c, key, endpoint, form, raw), nil
}
func (s Callbacks) complete(ctx context.Context, c apix.Call, key, endpoint, form, raw string) string {
	var binding map[string]any
	if json.Unmarshal([]byte(raw), &binding) != nil && json.Unmarshal([]byte(strings.ReplaceAll(raw, "'", "\"")), &binding) != nil || binding["app_key"] != key {
		return "invalid_state"
	}
	uid, valid := binding["uid"].(string)
	if !valid || uid == "" {
		return "invalid_state"
	}
	content := ""
	if form != "" {
		content = "application/x-www-form-urlencoded"
	}
	status, result, err := Do(ctx, c, s.Client, http.MethodPost, endpoint, "", content, strings.NewReader(form))
	if status != 0 && status != 200 {
		return "token_exchange_failed"
	}
	if err != nil || result == nil {
		return "server_error"
	}
	if taskintegrations.String(result, "access_token") == "" {
		return "no_access_token"
	}
	data := taskintegrations.Document{"connected": true, "access_token": result["access_token"]}
	if key == "asana" || key == "google_tasks" {
		data = Rotation(s.Clock, result)
		s.enrich(ctx, c, key, data)
	}
	if err = Save(ctx, s.Docs, callbackOwner{c, uid}, key, data, s.Clock.Now().UTC().Truncate(time.Microsecond)); err != nil {
		return "storage_failed"
	}
	return ""
}

func (s Callbacks) enrich(ctx context.Context, c apix.Call, key string, data taskintegrations.Document) {
	target := "https://app.asana.com/api/1.0/users/me"
	if key == "google_tasks" {
		target = "https://tasks.googleapis.com/tasks/v1/users/@me/lists"
	}
	code, result, err := Do(ctx, c, s.Client, http.MethodGet, target, "Bearer "+taskintegrations.String(data, "access_token"), "", nil)
	if err != nil || code != 200 {
		return
	}
	if key == "asana" {
		if person, ok := result["data"].(taskintegrations.Document); ok && taskintegrations.String(person, "gid") != "" {
			data["user_gid"] = person["gid"]
		}
		return
	}
	if items, ok := result["items"].([]any); ok && len(items) > 0 {
		if first, valid := items[0].(taskintegrations.Document); valid {
			data["default_list_id"], data["default_list_title"] = first["id"], first["title"]
		}
	}
}

// Do checks the live call, decodes a bounded response and closes the provider body.
func Do(ctx context.Context, c apix.Call, client *http.Client, method, target, authorization, content string, reader io.Reader) (int, taskintegrations.Document, error) {
	endpoint, e := url.Parse(target)
	if e != nil {
		return 0, nil, e
	}
	var origin string
	switch endpoint.Host {
	case "todoist.com":
		origin = "https://todoist.com"
	case "oauth2.googleapis.com":
		origin = "https://oauth2.googleapis.com"
	case "api.todoist.com":
		origin = "https://api.todoist.com"
	case "api.clickup.com":
		origin = "https://api.clickup.com"
	case "app.asana.com":
		origin = "https://app.asana.com"
	case "tasks.googleapis.com":
		origin = "https://tasks.googleapis.com"
	default:
		return 0, nil, errors.New("unknown task provider")
	}
	req, err := http.NewRequestWithContext(ctx, method, origin, reader)
	if err != nil {
		return 0, nil, err
	}
	req.URL.Path, req.URL.RawPath, req.URL.RawQuery = endpoint.Path, endpoint.RawPath, endpoint.RawQuery
	if authorization != "" {
		req.Header.Set("Authorization", authorization)
	}
	if content != "" {
		req.Header.Set("Content-Type", content)
	}
	if err = c.Err(); err != nil {
		return 0, nil, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	closeErr := resp.Body.Close()
	if err != nil {
		return 0, nil, errors.Join(err, closeErr)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var body taskintegrations.Document
	if err = decoder.Decode(&body); err != nil && resp.StatusCode == http.StatusBadRequest {
		body = taskintegrations.Document{"error_description": string(raw)}
	}
	return resp.StatusCode, body, err
}

// Rotation maps token lifetimes to the provider settings document.
func Rotation(clk clock.Clock, result taskintegrations.Document) taskintegrations.Document {
	patch := taskintegrations.Document{"connected": true, "access_token": result["access_token"]}
	if taskintegrations.String(result, "refresh_token") != "" {
		patch["refresh_token"] = result["refresh_token"]
	}
	if ttl, ok := result["expires_in"].(json.Number); ok {
		seconds, e := ttl.Float64()
		if e == nil && seconds != 0 {
			at := clk.Now().UTC().Add(time.Duration(seconds * float64(time.Second)))
			format := "2006-01-02T15:04:05-07:00"
			if at.Nanosecond()/1000 != 0 {
				format = "2006-01-02T15:04:05.000000-07:00"
			}
			patch["expires_at"] = at.Format(format)
		}
	}
	return patch
}

// Save merges a connection under the account fence.
func Save(ctx context.Context, docs *docstore.Store, c docstore.Live, key string, fields taskintegrations.Document, now time.Time) error {
	ref, err := docstore.Doc("users", c.Tenant(), "task_integrations", key)
	if err != nil {
		return err
	}
	return docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		var row taskintegrations.Document
		existing, e := tx.Get(ref, &row)
		if e != nil {
			return e
		}
		patch := map[string]any{"updated_at": now}
		if !existing {
			patch["created_at"] = now
		}
		for k, v := range fields {
			if v == nil {
				patch[k] = docstore.DeleteField
			} else {
				patch[k] = v
			}
		}
		return tx.Merge(ref, patch)
	})
}
