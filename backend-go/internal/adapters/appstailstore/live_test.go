package appstailstore_test

import (
	"encoding/json"
	"net/http"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type data = map[string]any

const actor = "fixture-actor"

type bench struct {
	h     http.Handler
	store appstailstore.Store
	docs  docstoretest.Bench
}

func open(t *testing.T) bench {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	docs := docstoretest.Open(t)
	s := appstailstore.Store{Docs: docs.Store, Redis: client, Prefix: redistest.Unique(t, "tail") + ":"}
	remote := offline{}
	p := appstail.Ports{Store: s, Clock: clock.System{}, NewID: func() string { return "created" }, BaseURL: "https://offline.invalid", Media: remote, Social: remote, Plugins: remote, Identity: remote, MCP: remote, Prompts: remote, Notify: remote.notify}
	return bench{mount(t, p), s, docs}
}

func (b bench) seed(t *testing.T, path string, d data) {
	t.Helper()
	if _, err := b.docs.Raw.Doc(path).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
}
func (b bench) read(t *testing.T, path string) data {
	t.Helper()
	doc, err := b.docs.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return doc.Data()
}

func (b bench) cache(t *testing.T, keys ...string) {
	t.Helper()
	for _, k := range keys {
		if err := b.store.Redis.SetEX(t.Context(), b.store.Prefix+k, "stale", time.Minute); err != nil {
			t.Fatal(err)
		}
	}
}
func (b bench) evicted(t *testing.T, keys ...string) {
	t.Helper()
	for _, k := range keys {
		if _, ok, err := b.store.Redis.Get(t.Context(), b.store.Prefix+k); err != nil || ok {
			t.Fatalf("eviction %s: %v %v", k, ok, err)
		}
	}
}

func TestTesterAndKeyVisibility(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/a", data{"uid": actor, "private": true})
	b.seed(t, "plugins_data/a/api_keys/key", data{"id": "key", "label": "demo", "created_at": time.Unix(1, 0), "hashed": "sensitive", "secret": "sensitive"})
	send(t, b.h, "GET", "apps/a/keys", "fixture-viewer", "", 404)
	keys := []string{"is_tester:fixture-viewer", "user_apps_slice:fixture-viewer:0", "user_apps_slice:fixture-viewer:1"}
	b.cache(t, keys...)
	send(t, b.h, "POST", "apps/tester", "admin", `{"uid":"fixture-viewer","apps":["a"],"extra":"saved"}`, 200)
	b.evicted(t, keys...)
	send(t, b.h, "GET", "apps/a/keys", "fixture-viewer", "", 403)
	for range 2 {
		send(t, b.h, "POST", "apps/tester/access", "admin", `{"uid":"fixture-viewer","app_id":"b"}`, 200)
	}
	send(t, b.h, "DELETE", "apps/tester/access", "admin", `{"uid":"fixture-viewer","app_id":"a"}`, 200)
	d := b.read(t, "testers/fixture-viewer")
	ids, ok := d["apps"].([]any)
	if !ok || len(ids) != 1 || ids[0] != "b" || d["extra"] != "saved" || d["added_at"] == nil {
		t.Fatal(d)
	}
	w := send(t, b.h, "GET", "apps/a/keys", actor, "", 200, "demo")
	if strings.Contains(w.Body.String(), "sensitive") {
		t.Fatal("key leaked")
	}
	b.seed(t, "plugins_data/a", data{"uid": actor, "private": true, "external_integration": data{"mcp_server_url": "x"}})
	send(t, b.h, "GET", "apps/a/keys", "fixture-viewer", "", 404)
}

func TestModeration(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/a", data{"uid": actor, "id": "a", "name": "visible", "private": false, "approved": false, "external_integration": data{"nested": []data{{"client_secret": "hidden"}}}})
	b.seed(t, "plugins_data/b", data{"uid": actor, "private": true, "approved": false, "name": "hidden"})
	w := send(t, b.h, "GET", "apps/public/unapproved", "admin", "", 200, "visible")
	if strings.Contains(w.Body.String(), "hidden") {
		t.Fatal(w.Body.String())
	}
	keys := []string{"apps:projection:v2:a", "cache:public_approved_apps:v3:zlib", "cache:Z2V0X3B1YmxpY19hcHByb3ZlZF9hcHBzX2RhdGE6djI=", "cache:Z2V0X3BvcHVsYXJfYXBwc19kYXRhOnYy"}
	b.cache(t, keys...)
	send(t, b.h, "PATCH", "apps/a/popular?value=yes", "admin", "", 200)
	b.evicted(t, keys...)
	if b.read(t, "plugins_data/a")["is_popular"] != true {
		t.Fatal("missing popular")
	}
	b.cache(t, keys...)
	send(t, b.h, "POST", "apps/a/approve?uid="+actor, "admin", "", 200)
	b.evicted(t, keys...)
	send(t, b.h, "GET", "apps/public/unapproved", "admin", "", 200, "[]")
	if b.read(t, "plugins_data/a")["approved"] != true {
		t.Fatal("approval missing")
	}
	send(t, b.h, "POST", "apps/a/reject?uid="+actor, "admin", "", 200)
	if d := b.read(t, "plugins_data/a"); d["approved"] != false || d["status"] != "rejected" {
		t.Fatal(d)
	}
}

func TestSummary(t *testing.T) {
	b := open(t)
	send(t, b.h, "GET", "summary-app-ids", "admin", "", 200, `"app_ids":[]`)
	send(t, b.h, "POST", "summary-app-ids/demo", "admin", "", 200, "added to")
	send(t, b.h, "POST", "summary-app-ids/demo", "admin", "", 200, "already exists")
	send(t, b.h, "GET", "summary-app-ids", "admin", "", 200, "demo")
	send(t, b.h, "DELETE", "summary-app-ids/demo", "admin", "", 200, "removed from")
	send(t, b.h, "DELETE", "summary-app-ids/demo", "admin", "", 404)
}

func TestPersonaAndSocial(t *testing.T) {
	b := open(t)
	send(t, b.h, "GET", "personas", actor, "", 404)
	b.seed(t, "users/"+actor, data{"display_name": "Tester"})
	b.seed(t, "plugins_data/p", data{"uid": actor, "id": "p", "name": "Maker", "username": "maker", "category": "personality-emulation", "author": "me", "image": "", "description": "", "capabilities": []string{"persona"}, "private": true, "oauth_tokens": "forbidden"})
	send(t, b.h, "GET", "personas", actor, "", 200, "Maker")
	w := send(t, b.h, "GET", "personas/maker", "admin", "", 200, `"doc_id":"p"`)
	if strings.Contains(w.Body.String(), "forbidden") {
		t.Fatal("leak")
	}
	send(t, b.h, "GET", "personas/twitter/profile?handle=@maker", actor, "", 200, `"persona_username":"maker"`)
	verify := "personas/twitter/verify-ownership?username=@maker&handle=@maker&persona_id=p"
	b.seed(t, "users/fixture-viewer", data{"display_name": "Viewer"})
	send(t, b.h, "GET", verify, "fixture-viewer", "", 403)
	send(t, b.h, "GET", verify, actor, "", 200, `"persona_id":"p"`)
	if b.read(t, "plugins_data/p")["twitter"] == nil {
		t.Fatal("link missing")
	}
	send(t, b.h, "DELETE", "personas/p", "admin", "", 200)
	send(t, b.h, "DELETE", "personas/p", "admin", "", 404)
	send(t, b.h, "GET", "personas/maker", "admin", "", 404)
	b.seed(t, "users/fixture-anon", data{"display_name": "A"})
	// Another account's persona holds this username and no Redis latch exists: the claim is
	// refused before any persona is written.
	b.seed(t, "plugins_data/held", data{"uid": "fixture-holder", "id": "held", "username": "maker", "category": "other", "capabilities": []string{"persona"}})
	send(t, b.h, "GET", verify, "fixture-anon", "", 409)
	if doc, err := b.docs.Raw.Doc("plugins_data/created").Get(t.Context()); err == nil && doc.Exists() {
		t.Fatal("a refused claim wrote a persona")
	}
	// An ordinary app's username field never holds a persona name.
	b.seed(t, "plugins_data/held", data{"uid": "fixture-holder", "id": "held", "username": "maker", "category": "other", "capabilities": []string{"chat"}})
	send(t, b.h, "GET", verify, "fixture-anon", "", 200, "created")
	if b.read(t, "plugins_data/created")["persona_prompt"] != "prompt" {
		t.Fatal("missing prompt")
	}
}

func TestMigrationAndThumbnail(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/p", data{"uid": "source"})
	send(t, b.h, "POST", "apps/migrate-owner?old_id=source", actor, `{"source_token":"bad"}`, 403)
	if b.read(t, "plugins_data/p")["uid"] != "source" {
		t.Fatal("unverified transfer")
	}
	send(t, b.h, "POST", "apps/migrate-owner?old_id=source", actor, `{"source_token":"proof"}`, 200, "Migration started")
	if b.read(t, "plugins_data/p")["uid"] != actor {
		t.Fatal("transfer failed")
	}
	send(t, b.h, "POST", "app/thumbnails", actor, "--thumb\r\nContent-Disposition: form-data; name=\"file\"; filename=\"demo.png\"\r\n\r\nimage\r\n--thumb--\r\n", 200, "offline-image")
}

func TestPlugin(t *testing.T) {
	b := open(t)
	b.seed(t, "plugins_data/a", data{"uid": actor, "private": true, "external_integration": data{"app_home_url": "setup"}})
	audio := "apps/a/backup-audio/c"
	send(t, b.h, "GET", audio, "", "", 401)
	send(t, b.h, "GET", audio, "plugin", "", 403)
	if _, err := b.store.Redis.Do(t.Context(), "SADD", b.store.Prefix+"users:"+actor+":enabled_plugins", "a"); err != nil {
		t.Fatal(err)
	}
	b.seed(t, "users/"+actor+"/conversations/c", data{"is_locked": true})
	send(t, b.h, "GET", audio, "plugin", "", 404)
	b.seed(t, "users/"+actor+"/conversations/c", data{"pre_pairing_quarantined": true})
	send(t, b.h, "HEAD", audio, "plugin", "", 404)
	send(t, b.h, "GET", audio, "plugin", "", 404)
	for _, value := range []any{true, time.Now()} {
		b.seed(t, "users/"+actor+"/conversations/c", data{"v3_owner_deleted": value})
		send(t, b.h, "HEAD", audio, "plugin", "", 404)
		send(t, b.h, "GET", audio, "plugin", "", 404)
	}
	b.seed(t, "users/"+actor+"/conversations/c", data{"is_locked": false, "v3_owner_deleted": false})
	send(t, b.h, "HEAD", audio, "plugin", "", 200)
	send(t, b.h, "GET", audio, "plugin", "", 200, "audio_files")
	w := send(t, b.h, "POST", "apps/a/zapier-connection", "plugin", "", 200, "offline-connection")
	if w.Header().Get("Cache-Control") != "no-store" {
		t.Fatal(w.Header())
	}
	send(t, b.h, "POST", "apps/a/zapier-connection", "plugin", "", 401, "already used")
}

func TestMCP(t *testing.T) {
	b := open(t)
	send(t, b.h, "POST", "apps/mcp", actor, `{"name":"demo","mcp_server_url":"direct/"}`, 200, `"requires_oauth":false`, "tools_count")
	send(t, b.h, "POST", "apps/created/mcp/authorize", actor, "", 422)
	send(t, b.h, "POST", "apps/created/mcp/refresh", "fixture-viewer", "", 403)
	b.seed(t, "plugins_data/created", data{"uid": actor, "private": false, "approved": true, "external_integration": data{"mcp_server_url": "direct", "mcp_oauth_tokens": data{"access_token": "expired", "refresh_token": "refresh"}}})
	send(t, b.h, "POST", "apps/created/mcp/refresh", actor, "", 200, "tools_count")
	d := b.read(t, "plugins_data/created")
	if d["approved"] != false || d["status"] != "under-review" {
		t.Fatal(d)
	}
}

func TestOAuth(t *testing.T) {
	b := open(t)
	send(t, b.h, "POST", "apps/mcp", actor, `{"name":"demo","mcp_server_url":"oauth"}`, 200, "auth_url", `"requires_oauth":true`)
	send(t, b.h, "POST", "apps/created/mcp/authorize", "fixture-viewer", "", 403)
	w := send(t, b.h, "POST", "apps/created/mcp/authorize", actor, "", 200)
	var result struct {
		URL string `json:"auth_url"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &result); err != nil {
		t.Fatal(err)
	}
	url := "apps/mcp/callback?code=code&state=" + result.URL
	send(t, b.h, "GET", url, "", "", 200, "Connected!", "&lt;tool&gt;")
	send(t, b.h, "GET", url, "", "", 400, "Invalid or expired")
	d := b.read(t, "plugins_data/created")
	if d["approved"] != false || d["status"] != "approved" {
		t.Fatal(d)
	}
	ids, err := b.store.Redis.SMembers(t.Context(), b.store.Prefix+"users:"+actor+":enabled_plugins")
	if err != nil || len(ids) != 1 || ids[0] != "created" {
		t.Fatal(ids, err)
	}
}
