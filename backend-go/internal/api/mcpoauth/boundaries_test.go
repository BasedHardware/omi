package mcpoauth

import (
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func TestCodeRaceAndReplay(t *testing.T) {
	f := live(t)
	db := f.store(t)
	verifier := strings.Repeat("v", 43)
	h := sha256.Sum256([]byte(verifier))
	code, err := db.Consent("client", "https://client.example/cb", "https://api.omi.me/v1/mcp", base64.RawURLEncoding.EncodeToString(h[:]), []string{"memories.read"})
	if err != nil {
		t.Fatal(err)
	}
	if !f.b.Exists(t, fmt.Sprintf("mcp_oauth_authorization_codes/%x", sha256.Sum256([]byte(code)))) {
		t.Fatal("code digest missing")
	}
	formData := map[string]string{"client_id": "client", "grant_type": "authorization_code", "redirect_uri": "https://client.example/cb", "code": code, "code_verifier": verifier}
	var wg sync.WaitGroup
	var wins atomic.Int32
	winner := make(chan object, 2)
	for range 2 {
		wg.Go(func() {
			pair, e := db.Exchange(formData)
			if e != nil {
				t.Error(e)
			}
			if len(pair) > 0 {
				wins.Add(1)
				winner <- pair
			}
		})
	}
	wg.Wait()
	if wins.Load() != 1 {
		t.Fatal("double redemption", wins.Load())
	}
	pair := <-winner
	token := str(pair, "access_token")
	storage := f.db(t.Context(), "")
	if id, e := storage.Identify(token, "https://api.omi.me/v1/mcp/sse"); e != nil || id.UID != f.uid {
		t.Fatal("alias audience", e)
	}
	if id, e := storage.Identify(token, "https://other.example/v1/mcp"); e != nil || id.UID != "" {
		t.Fatal("wrong audience", e)
	}
	req := map[string]string{"client_id": "client", "grant_type": "refresh_token", "refresh_token": str(pair, "refresh_token")}
	for range 3 {
		if r, e := db.Exchange(req); e != nil || len(r) == 0 {
			t.Fatal("rotation or grace failed", e)
		}
	}
	if r, e := db.Exchange(req); e != nil || len(r) != 0 {
		t.Fatal("replay above cap", e)
	}
	if id, e := storage.Identify(token, "https://api.omi.me/v1/mcp"); e != nil || id.UID != "" {
		t.Fatal("replay did not revoke", e)
	}
}
func TestTokenErrors(t *testing.T) {
	f := live(t)
	for _, tc := range []struct {
		data, want string
		status     int
	}{
		{"client_id=client&grant_type=refresh_token", "refresh_token is required", 400},
		{"client_id=client&grant_type=authorization_code", "code, redirect_uri, and code_verifier are required", 400},
		{"client_id=client&grant_type=password", "unsupported_grant_type", 400},
		{"client_id=other&client_secret=sensitive", "invalid_client", 401},
	} {
		w := f.request(t, "POST", "/token", "", tc.data, tc.status)
		contains(t, w, tc.want)
		if w.Header().Get("Pragma") != "no-cache" || strings.Contains(w.Body.String(), "sensitive") {
			t.Fatal("unsafe token error")
		}
	}
	contains(t, f.request(t, "POST", "/token", "", "[]", 400, "Content-Type", "application/json"), "invalid_request")
}
func TestGrantFence(t *testing.T) {
	f := live(t)
	key := decode(t, f.request(t, "POST", "/v1/mcp/keys", "owner", `{"name":"writer"}`, 200))
	raw := str(key, "key")
	const path = "/v1/mcp/memories"
	f.request(t, "POST", path, raw, `{"content":"ok"}`, 200)
	if _, err := f.b.Raw.Doc("users/" + f.uid + "/memory_control/app_key_memory_grants").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.request(t, "POST", path, raw, `{"content":"blocked"}`, 403)
	contains(t, f.request(t, "POST", "/v1/mcp", raw, `{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"create_memory","arguments":{"content":"test"}}}`, 200), "authorization_denied")
	f.b.Mark(t, f.uid, object{"wipe_status": "pending"})
	if _, err := f.store(t).CreateKey("denied", []string{"memories.read"}, true); err == nil {
		t.Fatal("deletion marker ignored")
	}
}
func TestWire(t *testing.T) {
	f := live(t)
	const path = "/v1/mcp"
	for _, tc := range []struct{ body, part string }{
		{`[]`, "empty JSON-RPC batch"},
		{`{"jsonrpc":"2.0","id":1,"method":"initialize"}`, "2025-11-25"},
		{`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":false}`, "-32602"},
		{`{"jsonrpc":"2.0","id":"id","method":"other"}`, "-32601"},
		{`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"other"}}`, "Unknown tool"},
		{`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_conversation_by_id","arguments":{"conversation_id":"missing"}}}`, "not_found"},
		{`[{"jsonrpc":"2.0","id":1,"method":"ping"}]`, "result"},
	} {
		contains(t, f.request(t, "POST", path, "limited", tc.body, 200), tc.part)
	}
	const list = `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`
	contains(t, f.request(t, "POST", path, "limited", list, 400, "Mcp-Protocol-Version", "unsupported"), "-32022")
	contains(t, f.request(t, "POST", path, "limited", list, 400, "Mcp-Protocol-Version", version), "-32602")
	if reg, err := loadRegistry(registryGen); err != nil || len(reg.list(supported())) != 23 {
		t.Fatal("tool registry", err)
	} else {
		tools := fmt.Sprintf("%s", reg.list([]string{"memories.read"}))
		if !strings.Contains(tools, `"search_memories"`) || strings.Contains(tools, `"search_omi"`) {
			t.Fatal("a connection that may read only memories must keep its search")
		}
	}
}
func TestFailedCallback(t *testing.T) {
	f := live(t)
	s, _, err := f.store(t).State(google, false)
	if err != nil {
		t.Fatal(err)
	}
	const cb = "/v2/integrations/google-calendar/callback?code=failed&state="
	contains(t, f.request(t, "GET", cb+s, "", "", 200), "server_error")
	contains(t, f.request(t, "GET", cb+s, "", "", 200), "invalid_state")
	if f.b.Exists(t, "users/"+f.uid+"/integrations/google_calendar") {
		t.Fatal("failure persisted")
	}
}
