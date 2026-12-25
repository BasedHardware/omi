package mcpoauth

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func decode(t *testing.T, w *httptest.ResponseRecorder) object {
	t.Helper()
	var d object
	if err := json.Unmarshal(w.Body.Bytes(), &d); err != nil {
		t.Fatal(err)
	}
	return d
}
func contains(t *testing.T, w *httptest.ResponseRecorder, s string) {
	t.Helper()
	if !strings.Contains(w.Body.String(), s) {
		t.Fatalf("expected %q in %.250s", s, w.Body.String())
	}
}
func TestRoutes(t *testing.T) {
	u := Unit(Ports{})
	if len(u.Routes) != 46 {
		t.Fatalf("routes %d", len(u.Routes))
	}
	// These routes are already declared by other units on the same API.
	owners := map[string]string{
		"GET /v1/mcp/keys":                                 "developer",
		"GET /v1/mcp/keys/scopes":                          "developer",
		"GET /v1/integrations/{app_key}":                   "integrations",
		"GET /v2/integrations/{app_id}/memories":           "integrations",
		"GET /v2/integrations/{app_id}/conversations":      "integrations",
		"GET /v1/users/developer/webhook/{wtype}":          "usercontent",
		"POST /v1/users/developer/webhook/{wtype}":         "usercontent",
		"POST /v1/users/developer/webhook/{wtype}/enable":  "usercontent",
		"POST /v1/users/developer/webhook/{wtype}/disable": "usercontent",
		"GET /v1/users/developer/webhooks/status":          "usercontent",
	}
	for _, r := range u.Routes {
		key := r.Method + " " + r.Pattern
		if owner, exists := owners[key]; exists {
			t.Errorf("%s already registered by %s", key, owner)
		}
		owners[key] = u.Name
		if r.Policy.Effect == apix.EffectUnclassified {
			t.Fatal(r.Pattern)
		}
	}
}
func TestKeys(t *testing.T) {
	f := live(t)
	const path = "/v1/mcp/keys"
	f.request(t, "POST", path, "", "", 401)
	f.request(t, "POST", path, "owner", `{"name":" "}`, 422)
	f.request(t, "POST", path, "owner", `{"name":"x","scopes":[]}`, 400)
	key := decode(t, f.request(t, "POST", path, "owner", `{"name":" test ","scopes":["memories.read","memories.read"]}`, 200))
	raw, id := str(key, "key"), str(key, "id")
	if len(raw) != 40 || !strings.HasPrefix(raw, "omi_mcp_") || key["name"] != "test" {
		t.Fatal("key projection")
	}
	doc, err := f.b.Raw.Doc("mcp_api_keys/" + id).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(raw[8:])))
	if doc.Data()["hashed_key"] != hash || doc.Data()["key"] != nil || !f.b.Exists(t, "users/"+f.uid+"/memory_control/app_key_memory_grants") {
		t.Fatal("storage contract")
	}
	f.request(t, "GET", "/v1/mcp/memories", raw, "", 200)
	f.request(t, "POST", "/v1/mcp/memories", raw, "{}", 403)
	db := f.db(t.Context(), f.uid)
	who, e := db.Identify(raw, "")
	if e != nil {
		t.Fatal(e)
	}
	if allowed, e := db.MemoryAccess(who.Key, false, false); e != nil || !allowed {
		t.Fatal("grant not seeded", e)
	}
	keys, err := db.Keys()
	if err != nil || len(keys) != 1 || keys[0]["id"] != id {
		t.Fatal("key metadata", err)
	}
	list, err := json.Marshal(keys)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(list), raw) || strings.Contains(string(list), hash) {
		t.Fatal("secret in list")
	}
	f.request(t, "DELETE", path+"/"+id, strings.TrimPrefix(apitest.Bearer("other"), "Bearer "), "", 204)
	if !f.b.Exists(t, "mcp_api_keys/"+id) {
		t.Fatal("cross-owner delete")
	}
	f.request(t, "DELETE", path+"/"+id, "owner", "", 204)
	if keys, err := db.Keys(); err != nil || len(keys) != 0 {
		t.Fatal("deleted key visible", err)
	}
	f.request(t, "GET", "/v1/mcp/memories", raw, "", 401)
}
func TestIntegration(t *testing.T) {
	f := live(t)
	const root = "/v1/integrations/"
	f.request(t, "PUT", root+"google-calendar", "owner", `{"access_token":"inject"}`, 409)
	w := f.request(t, "PUT", root+"custom", "owner", `{"connected":true,"access_token":"secret"}`, 200)
	if !f.b.Exists(t, "users/"+f.uid+"/integrations/custom") {
		t.Fatal("missing custom integration")
	}
	if strings.Contains(w.Body.String(), "secret") {
		t.Fatal("secret exposed")
	}
	f.request(t, "DELETE", root+"custom", "owner", "", 204)
	f.request(t, "DELETE", root+"custom", "owner", "", 404)
	f.request(t, "GET", root+"gmail/oauth-url", "owner", "", 409)
	f.request(t, "GET", root+"other/oauth-url", "owner", "", 400)
	data := decode(t, f.request(t, "GET", root+"calendar/oauth-url", "owner", "", 200))
	u, err := url.Parse(str(data, "auth_url"))
	if err != nil {
		t.Fatal(err)
	}
	state := u.Query().Get("state")
	if len(state) != 43 || strings.Contains(u.Query().Get("scope"), "gmail") {
		t.Fatal("bad authorization request")
	}
	const cb = "/v2/integrations/google-calendar/callback"
	contains(t, f.request(t, "GET", cb, "", "", 200), "missing_code")
	path := cb + "?code=ok&state=" + state
	contains(t, f.request(t, "GET", path, "", "", 200), "success=true")
	contains(t, f.request(t, "GET", path, "", "", 200), "invalid_state")
	if !f.b.Exists(t, "users/"+f.uid+"/integrations/google_calendar") {
		t.Fatal("missing integration")
	}
	f.request(t, "DELETE", root+"gmail", "owner", "", 204)
}
func TestStateRace(t *testing.T) {
	f := live(t)
	db := f.store(t)
	state, challenge, err := db.State(google, true)
	if err != nil {
		t.Fatal(err)
	}
	for _, prefix := range []string{"oauth_state:", "oauth_code_verifier:"} {
		if ttl := f.ttl(prefix + state); ttl > 600*time.Second || ttl < 595*time.Second {
			t.Fatal(ttl)
		}
	}
	var wg sync.WaitGroup
	var winners atomic.Int32
	for range 8 {
		wg.Go(func() {
			uid, v, e := db.Consume(google, state, true)
			if e != nil {
				t.Error(e)
			}
			if uid != "" {
				sum := sha256.Sum256([]byte(v))
				if uid != f.uid || base64.RawURLEncoding.EncodeToString(sum[:]) != challenge {
					t.Error("state mismatch")
				}
				winners.Add(1)
			}
		})
	}
	wg.Wait()
	if winners.Load() != 1 {
		t.Fatal(winners.Load())
	}
}
func TestApp(t *testing.T) {
	f := live(t)
	w := f.request(t, "GET", "/v1/oauth/authorize?app_id=app", "", "", 200)
	cookie := w.Result().Cookies()[0]
	if !cookie.Secure || !cookie.HttpOnly || cookie.MaxAge != 600 {
		t.Fatal("csrf cookie")
	}
	const path = "/v1/oauth/token"
	data := "firebase_id_token=verified&app_id=app&state=xyz&csrf_token=" + cookie.Value
	f.request(t, "POST", path, "", data, 403)
	f.request(t, "POST", path, "", data, 403, "Cookie", cookie.Name+"=other")
	w = f.request(t, "POST", path, "", data, 200, "Cookie", cookie.Name+"="+cookie.Value)
	contains(t, w, `"state":"xyz"`)
	contains(t, w, f.uid)
}
func TestToken(t *testing.T) {
	f := live(t)
	v := strings.Repeat("a", 43)
	sum := sha256.Sum256([]byte(v))
	fields := "client_id=client&redirect_uri=https://client.example/cb&response_type=code&code_challenge_method=S256&scope=memories.read&state=a%26b&code_challenge=" + base64.RawURLEncoding.EncodeToString(sum[:])
	f.request(t, "GET", "/authorize?"+fields, "", "", 200)
	f.request(t, "GET", "/authorize?"+fields+"&redirect_uri=https://other.example", "", "", 400)
	w := f.request(t, "POST", "/authorize", "", fields+"&firebase_id_token=verified", 200)
	u, err := url.Parse(str(decode(t, w), "redirect_uri"))
	if err != nil {
		t.Fatal(err)
	}
	if u.Query().Get("state") != "a&b" || u.Query().Get("iss") == "" {
		t.Fatal("issuer or state")
	}
	code := u.Query().Get("code")
	data := "client_id=client&grant_type=authorization_code&code=" + code + "&redirect_uri=https://client.example/cb&code_verifier="
	contains(t, f.request(t, "POST", "/token", "", data+v+"&client_secret=wrong", 401), "invalid_client")
	contains(t, f.request(t, "POST", "/token", "", data+v+"&resource=wrong", 400), "invalid_target")
	contains(t, f.request(t, "POST", "/token", "", data+strings.Repeat("b", 43), 400), "invalid_grant")
	w = f.request(t, "POST", "/token", "", data+v, 200)
	pair := decode(t, w)
	f.request(t, "GET", "/v1/mcp/memories", str(pair, "access_token"), "", 200)
	if w.Header().Get("Cache-Control") != "no-store" || !strings.HasPrefix(str(pair, "access_token"), "omi_oat_") {
		t.Fatal("token contract")
	}
	f.request(t, "POST", "/token", "", data+v, 400)
	refresh := "grant_type=refresh_token&client_id=client&refresh_token=" + str(pair, "refresh_token")
	f.request(t, "POST", "/token", "", refresh+"&scope=memories.write", 400)
	next := decode(t, f.request(t, "POST", "/token", "", refresh, 200))
	if next["refresh_token"] == pair["refresh_token"] {
		t.Fatal("rotation")
	}
	const path = "/v1/mcp/oauth/grants"
	contains(t, f.request(t, "GET", path, "owner", "", 200), "connector_access")
	grants, err := f.store(t).Grants()
	if err != nil || len(grants) != 1 {
		t.Fatal("grant list", err)
	}
	f.request(t, "DELETE", path+"/unknown", "owner", "", 404)
	f.request(t, "DELETE", path+"/"+str(grants[0], "id"), "owner", "", 204)
	f.request(t, "POST", "/token", "", refresh, 400)
	doc, e := f.b.Raw.Doc(fmt.Sprintf("mcp_oauth_refresh_tokens/%x", sha256.Sum256([]byte(str(next, "refresh_token"))))).Get(t.Context())
	if e != nil || doc.Data()["revoked_at"] == nil {
		t.Fatal("token family was not revoked", e)
	}
	f.request(t, "GET", "/v1/mcp/memories", str(pair, "access_token"), "", 401)
}
func TestDiscovery(t *testing.T) {
	f := live(t)
	const root = "/.well-known/oauth-protected-resource"
	for _, path := range []string{root, root + "/v1/mcp", root + "/v1/mcp/sse", "/.well-known/oauth-authorization-server"} {
		w := f.request(t, "GET", path, "", "", 200)
		contains(t, w, "scopes_supported")
		f.request(t, "HEAD", path, "", "", 200)
	}
	f.request(t, "GET", "/.well-known/openai-apps-challenge", "", "", 200)
	contains(t, f.request(t, "GET", "/v1/mcp/sse/info", "", "", 200), version)
}
func TestTransport(t *testing.T) {
	f := live(t)
	key := str(decode(t, f.request(t, "POST", "/v1/mcp/keys", "owner", `{"name":"mcp"}`, 200)), "key")
	for _, path := range []string{"/v1/mcp", "/v1/mcp/", "/v1/mcp/sse"} {
		f.request(t, "GET", path, "", "", 405)
		f.request(t, "HEAD", path, key, "", 200)
		f.request(t, "DELETE", path, key, "", 204)
		f.request(t, "POST", path, key, "{", 400)
		contains(t, f.request(t, "POST", path, key, `{}`, 200), "-32600")
		contains(t, f.request(t, "POST", path, key, `{"jsonrpc":"2.0","method":"tools/list","id":1}`, 200), "get_memories")
		f.request(t, "POST", path, key, `{"jsonrpc":"2.0","method":"notifications/initialized"}`, 202)
		const call = `{"jsonrpc":"2.0","method":"tools/call","id":3,"params":{"name":"get_memories"}}`
		contains(t, f.request(t, "POST", path, "limited", call, 200), "-32003")
		contains(t, f.request(t, "POST", path, key, call, 200, "Accept", "text/event-stream"), "event: message")
	}
}
func TestProductRoutes(t *testing.T) {
	f := live(t)
	key := str(decode(t, f.request(t, "POST", "/v1/mcp/keys", "owner", `{"name":"mcp"}`, 200)), "key")
	const path = "/v1/mcp/memories"
	f.request(t, "GET", path, "limited", "", 403)
	f.request(t, "GET", path, key, "", 200)
	f.request(t, "POST", path, key, `{"content":"test"}`, 200)
	f.request(t, "PATCH", path+"/one?value=text", key, "", 200)
	f.request(t, "DELETE", path+"/one", key, "", 200)
	for _, resource := range []string{"memories", "conversations"} {
		path := "/v1/mcp/" + resource + "/search"
		f.request(t, "GET", path, key, "", 422)
		f.request(t, "GET", path+"?query=test", key, "", 200)
	}
	f.request(t, "GET", "/v1/mcp/conversations/deleted", key, "", 200)
	f.request(t, "GET", "/v1/mcp/memories?sort=wrong", key, "", 400)
	const conv = "/v1/mcp/conversations"
	f.request(t, "GET", conv, "limited", "", 200)
	f.request(t, "GET", conv+"/one", "limited", "", 404)
	if _, err := f.b.Raw.Doc("users/"+f.uid+"/conversations/one").Set(t.Context(), object{"id": "one"}); err != nil {
		t.Fatal(err)
	}
	contains(t, f.request(t, "GET", conv+"/one", "limited", "", 200), "one")
	for _, k := range []string{"memories", "conversations"} {
		const root = "/v2/integrations/app/"
		f.request(t, "POST", root+"user/"+k+"?uid=other", "integration", `{"text":"x"}`, 403)
		f.request(t, "POST", root+"user/"+k+"?uid="+f.uid, "integration", `{"text":"x"}`, 200)
	}
}
