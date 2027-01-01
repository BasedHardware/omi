package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"net"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestMCPVoiceDeadline(t *testing.T) {
	start := time.Now()
	for _, tc := range []struct{ admission, requested, end time.Duration }{
		{500 * time.Millisecond, 20 * time.Second, 20500 * time.Millisecond},
		{5 * time.Second, 20 * time.Second, 21 * time.Second},
		{6 * time.Second, 20 * time.Second, 21 * time.Second},
		{5 * time.Second, 50 * time.Second, 55 * time.Second},
	} {
		end := voiceDeadline(start, start.Add(tc.admission), tc.requested)
		if got := end.Sub(start); got != tc.end {
			t.Fatalf("admission %s, requested %s: ends at %s, want %s", tc.admission, tc.requested, got, tc.end)
		}
	}
}

func TestMCPAuthBudget(t *testing.T) {
	state := &mcpAdmission{started: time.Now()}
	ctx := context.WithValue(t.Context(), mcpScopeKey{}, state)
	auth := mcpAuth{resource: "https://api.omi.me/v1/mcp", lookup: func(ctx context.Context, _, _, _ string) ([]map[string]any, error) {
		if d, ok := ctx.Deadline(); !ok || !d.Equal(state.started.Add(mcpBudget)) || time.Until(d) > 5*time.Second {
			t.Fatal("unbounded authority read")
		}
		return nil, context.DeadlineExceeded
	}}
	for _, token := range []string{"omi_mcp_" + strings.Repeat("a", 32), "omi_oat_test"} {
		in := apix.Input{Header: func(string) string { return "Bearer " + token }, HeaderValues: func(string) []string { return []string{token} }}
		if _, err := auth.Authenticate(ctx, apix.AuthMCPKey, in); err == nil || err.Status != 503 {
			t.Fatalf("outage: %v", err)
		}
	}
}

func TestMCPHostedHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	cfg := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", cfg.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("OMI_ENV_STAGE", "local")
	t.Setenv("MCP_RESOURCE_URL", "https://api.omi.me/v1/mcp")
	t.Setenv("MCP_AUTHORIZATION_SERVER_URL", "https://api.omi.me")
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	b := &batch{}
	t.Cleanup(func() {
		if e := b.close(); e != nil {
			t.Error(e)
		}
	})
	server, err := b.server(ctx, options{mode: ModeReadOnly, names: []string{"mcp-hosted"}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	if b.redis == b.voiceRedis {
		t.Fatal("blocking read shares the admission pool")
	}
	run := func(ctx context.Context, method, path, key string) *httptest.ResponseRecorder {
		r := httptest.NewRequestWithContext(ctx, method, path, nil)
		if key != "" {
			r.Header.Set("Authorization", "Bearer "+key)
		}
		w := httptest.NewRecorder()
		server.Handler().ServeHTTP(w, r)
		return w
	}
	want := func(w *httptest.ResponseRecorder, status int) {
		t.Helper()
		if w.Code != status {
			t.Fatalf("got %d, want %d: %s", w.Code, status, w.Body.String())
		}
	}
	write := func(path string, d map[string]any) {
		t.Helper()
		if _, e := bench.Raw.Doc(path).Set(ctx, d); e != nil {
			t.Fatal(e)
		}
	}
	uid := redistest.Unique(t, "mcp-")
	secret := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))[:32]
	key := "omi_mcp_" + secret
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(secret)))
	cred := map[string]any{"user_id": uid, "hashed_key": hash, "app_id": "app", "scopes": []string{"chat.read"}, "explicit_scopes": true}
	write("mcp_api_keys/key", cred)
	const wait = mcpoauth.WaitPath
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		got := run(ctx, "GET", path, "")
		want(got, 405)
		if got.Header().Get("Allow") != "POST, HEAD, DELETE" {
			t.Fatal("transport allow")
		}
		want(run(ctx, "HEAD", path, key), 200)
		want(run(ctx, "DELETE", path, key), 204)
		want(run(ctx, "POST", path, key), 400)
		got = run(ctx, "HEAD", path, "")
		want(got, 401)
		if !strings.Contains(got.Header().Get("WWW-Authenticate"), "oauth-protected-resource"+strings.TrimSuffix(path, "/")+"\"") {
			t.Fatal("wrong resource challenge")
		}
	}
	want(run(ctx, "GET", "/v1/mcp/other", key), 404)
	want(run(ctx, "POST", "/token", key), 404)
	oat := "omi_oat_" + uid
	grant := map[string]any{"uid": uid, "client_id": "client", "id": uid, "status": "active", "resource": "https://api.omi.me/v1/mcp/sse", "revoked_at": nil, "scopes": []string{"chat.read"}}
	write("mcp_oauth_grants/"+uid, grant)
	tokenPath := fmt.Sprintf("mcp_oauth_access_tokens/%x", sha256.Sum256([]byte(oat)))
	token := map[string]any{"uid": uid, "grant_id": uid, "client_id": "client", "resource": grant["resource"], "revoked_at": nil, "scopes": grant["scopes"], "expires_at": time.Now().Add(time.Hour)}
	write(tokenPath, token)
	want(run(ctx, "HEAD", "/v1/mcp", oat), 200)
	want(run(ctx, "GET", wait, oat), 401)
	token["expires_at"] = time.Now().Add(-time.Second)
	write(tokenPath, token)
	want(run(ctx, "HEAD", "/v1/mcp", oat), 401)
	token["expires_at"] = time.Now().Add(time.Hour)
	token["resource"] = "https://different.invalid/v1/mcp"
	write(tokenPath, token)
	want(run(ctx, "HEAD", "/v1/mcp", oat), 401)
	token["resource"] = grant["resource"]
	grant["status"] = "revoked"
	write(tokenPath, token)
	write("mcp_oauth_grants/"+uid, grant)
	want(run(ctx, "HEAD", "/v1/mcp", oat), 401)
	grant["status"] = "active"
	write("mcp_oauth_grants/"+uid, grant)
	for _, scope := range [][]string{{"goals.read"}, {"chat.read", "chat.read"}, {"unknown"}} {
		token["scopes"] = scope
		write(tokenPath, token)
		want(run(ctx, "HEAD", "/v1/mcp/sse", oat), 401)
	}
	token["scopes"] = grant["scopes"]
	write(tokenPath, token)
	if err = b.redis.SetEX(ctx, fmt.Sprintf("mcp:oauth:revoked:%x", sha256.Sum256([]byte(uid))), "1", time.Hour); err != nil {
		t.Fatal(err)
	}
	want(run(ctx, "DELETE", "/v1/mcp", oat), 401)
	for _, q := range []string{"after=bad", "after=12345678901234567890-1", "wait_seconds=0", "wait_seconds=51", "wait_seconds=bad"} {
		want(run(ctx, "GET", wait+"?"+q, key), 422)
	}
	got := run(ctx, "GET", wait+"?wait_seconds=1&after=0-0", key)
	want(got, 200)
	if strings.TrimSpace(got.Body.String()) != `{"cursor":"0-1","message_ids":[]}` || got.Header().Get("Cache-Control") != "private, no-store" {
		t.Fatalf("initial row %s", got.Body.String())
	}
	for _, activity := range []string{"v3:agent_reader:" + uid, "users:" + uid + ":active:mcp"} {
		if val, found, e := b.redis.Get(ctx, activity); e != nil || !found || val != "1" {
			t.Fatal("activity hint missing")
		}
	}
	stream := fmt.Sprintf("chat:voice-wake:%x", sha256.Sum256([]byte(uid)))
	if ttl, exists, _, e := b.redis.TTL(ctx, stream); e != nil || !exists || ttl < 115*time.Second || ttl > 120*time.Second {
		t.Fatal("stream lease", ttl, e)
	}
	got = run(ctx, "GET", wait+"?wait_seconds=1&after=9-1", key)
	want(got, 200)
	if strings.TrimSpace(got.Body.String()) != `{"cursor":"9-1","message_ids":[]}` {
		t.Fatal("timeout changed cursor")
	}
	publish := func(id string) {
		t.Helper()
		if _, e := b.redis.Do(ctx, "XADD", stream, "NOMKSTREAM", "MAXLEN", "64", id, "id", "private-id"); e != nil {
			t.Fatal(e)
		}
	}
	publish("1-1")
	got = run(ctx, "GET", wait, key)
	want(got, 200)
	if strings.TrimSpace(got.Body.String()) != `{"cursor":"1-1","message_ids":["private-id"]}` {
		t.Fatalf("wake: %s", got.Body.String())
	}

	// The stream exists already. Detect a pending XREAD on this private
	// Redis instance before changing authority and waking the blocked client.
	begin := func(ctx context.Context, after string) <-chan *httptest.ResponseRecorder {
		t.Helper()
		done := make(chan *httptest.ResponseRecorder, 1)
		go func() { done <- run(ctx, "GET", wait+"?wait_seconds=50&after="+after, key) }()
		deadline := time.Now().Add(3 * time.Second)
		for time.Now().Before(deadline) {
			info, e := b.redis.Do(ctx, "CLIENT", "LIST")
			if e != nil {
				t.Fatal(e)
			}
			for line := range strings.SplitSeq(info.Str, "\n") {
				if strings.Contains(line, "cmd=xread") && strings.Contains(line, "flags=b") {
					return done
				}
			}
			time.Sleep(5 * time.Millisecond)
		}
		t.Fatal("wait did not start")
		return nil
	}
	finish := func(done <-chan *httptest.ResponseRecorder, code int) {
		t.Helper()
		select {
		case out := <-done:
			want(out, code)
			if strings.Contains(out.Body.String(), "private-id") {
				t.Fatal("leaked wake")
			}
		case <-time.After(3 * time.Second):
			t.Fatal("wait did not finish")
		}
	}
	poll, stop := context.WithCancel(ctx)
	done := begin(poll, "1-1")
	got = run(ctx, "GET", wait, key)
	want(got, 503)
	if got.Header().Get("Retry-After") != "5" {
		t.Fatal("busy retry")
	}
	stop()
	finish(done, 200) // apix writes nothing after client cancellation.
	done = begin(ctx, "1-1")
	cred["scopes"] = []string{"goals.read"}
	write("mcp_api_keys/key", cred)
	publish("2-1")
	finish(done, 403)
	want(run(ctx, "GET", wait, key), 403)
	cred["scopes"] = []string{"chat.read"}
	write("mcp_api_keys/key", cred)
	done = begin(ctx, "2-1")
	bench.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	publish("3-1")
	finish(done, 403)
	bench.Mark(t, uid, map[string]any{"wipe_status": "cancelled"})
	done = begin(ctx, "3-1")
	cred["user_id"] = "other-owner"
	write("mcp_api_keys/key", cred)
	publish("4-1")
	finish(done, 403)
	cred["user_id"] = uid
	write("mcp_api_keys/key", cred)
	done = begin(ctx, "4-1")
	if err = b.redis.SetEX(ctx, "api_key:revoked:mcp:"+hash, "1", time.Hour); err != nil {
		t.Fatal(err)
	}
	publish("5-1")
	finish(done, 401)
	want(run(ctx, "HEAD", "/v1/mcp", key), 401)
}

type eventCall struct {
	apix.Call
	principal apix.Principal
}

func (c eventCall) Principal() apix.Principal { return c.principal }
func (c eventCall) Tenant() string            { return c.principal.Tenant }

func TestMCPEventGrant(t *testing.T) {
	product := &mcpReads{}
	for _, tc := range []struct {
		app     string
		allowed bool
	}{
		{"omi-chatgpt-prod", true}, {"omi-chatgpt-dev", true}, {"https://chatgpt.com/oauth/client.json", true},
		{"https://chatgpt.com/oauth/codex/client.json", false}, {"omi-claude-prod", false}, {"omi-chatgpt-prod-extra", false},
	} {
		state := &mcpAdmission{}
		id := &state.identity
		id.UID, id.App, id.Key = "owner", tc.app, "grant"
		id.Scopes = []string{"chat.read"}
		principal := apix.Principal{Class: apix.AuthMCPOAuth, Tenant: id.UID, Scopes: id.Scopes, RateKey: mcpRateKey(*id)}
		state.oauth = &principal
		ctx := context.WithValue(t.Context(), mcpScopeKey{}, state)
		call := eventCall{principal: principal}
		if product.CanListEvents(ctx, call) != tc.allowed {
			t.Fatalf("unexpected access for %s", tc.app)
		}
		if !tc.allowed {
			continue
		}
		for _, change := range []func(*apix.Principal){
			func(p *apix.Principal) { p.Class = apix.AuthMCPKey },
			func(p *apix.Principal) { p.Tenant = "other" },
			func(p *apix.Principal) { p.RateKey = "other" },
			func(p *apix.Principal) { p.Scopes = nil },
		} {
			bad := call
			change(&bad.principal)
			if product.CanListEvents(ctx, bad) {
				t.Fatal("accepted mismatched principal")
			}
		}
		state.oauth = nil
		if product.CanListEvents(ctx, call) || product.CanListEvents(t.Context(), call) {
			t.Fatal("missing OAuth admission")
		}
		state.oauth = &principal
		id.Key = ""
		call.principal.RateKey = mcpRateKey(*id)
		if product.CanListEvents(ctx, call) {
			t.Fatal("missing grant")
		}
	}
}
