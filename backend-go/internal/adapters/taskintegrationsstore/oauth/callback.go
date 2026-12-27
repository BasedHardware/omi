// Package oauth handles provider state and fenced grant persistence.
package oauth

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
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
	ctx, c, cancel := apix.ProviderCall(ctx, c)
	defer cancel()
	raw, ok, err := s.Redis.GetDel(ctx, "oauth_state:"+state)
	if err != nil {
		return "", err
	}
	if !ok || raw == "" {
		return "invalid_state", nil
	}
	return s.complete(ctx, c, key, endpoint, form, raw), nil
}

func (s Callbacks) complete(ctx context.Context, c apix.Call, key, endpoint, form, raw string) string {
	var binding map[string]any
	if json.Unmarshal([]byte(raw), &binding) != nil && json.Unmarshal([]byte(strings.ReplaceAll(raw, "'", "\"")), &binding) != nil || binding["app_key"] != key {
		return "invalid_state"
	}
	if _, exists := binding["uid"]; !exists {
		return "malformed_state"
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
		if data == nil {
			return "server_error"
		}
		s.enrich(ctx, c, key, data)
	}
	if err = save(ctx, s.Docs, callbackOwner{c, uid}, key, data, s.Clock.Now().UTC().Truncate(time.Microsecond)); err != nil {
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

func save(ctx context.Context, docs *docstore.Store, c docstore.Live, key string, fields taskintegrations.Document, now time.Time) error {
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
		var id [16]byte
		rand.Read(id[:])
		id[6] = id[6]&0x0f | 0x40
		id[8] = id[8]&0x3f | 0x80
		access := taskintegrations.String(fields, "access_token")
		refresh := taskintegrations.String(fields, "refresh_token")
		marks := []string{fmt.Sprintf("%x", sha256.Sum256([]byte(access))), ""}
		if refresh != "" {
			marks[1] = fmt.Sprintf("%x", sha256.Sum256([]byte(refresh)))
		}
		patch := map[string]any{"updated_at": now, "connection_id": fmt.Sprintf("%x", id), "credential_marks": marks, "sign_in_refused": false}
		if refresh == "" {
			patch["refresh_token"] = docstore.DeleteField
		}
		if fields["expires_at"] == nil {
			patch["expires_at"] = docstore.DeleteField
		}
		if !existing {
			patch["created_at"] = now
		}
		maps.Copy(patch, fields)
		return tx.Merge(ref, patch)
	})
}
