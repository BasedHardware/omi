package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type rpcDoc = map[string]any

type rpcFixture struct {
	t               *testing.T
	b               *batch
	uid, key, oauth string
	h, pages        http.Handler
	write           func(string, rpcDoc)
	writeMany       func(count int, row func(i int) (string, rpcDoc))
	calls           atomic.Int32
}

func newRPC(t *testing.T) *rpcFixture {
	t.Helper()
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
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("z", 32))
	t.Setenv("MEMORY_V3_CURSOR_SECRET", strings.Repeat("u", 32))
	t.Setenv("TYPESENSE_HOST", "search.invalid")
	t.Setenv("TYPESENSE_API_KEY", "test-index")
	f := &rpcFixture{t: t, uid: redistest.Unique(t, "rpc-")}
	f.write = func(path string, d rpcDoc) {
		t.Helper()
		if _, e := bench.Raw.Doc(path).Set(t.Context(), d); e != nil {
			t.Fatal(e)
		}
	}
	f.writeMany = func(count int, row func(i int) (string, rpcDoc)) {
		t.Helper()
		writer := bench.Raw.BulkWriter(t.Context())
		written := make([]func() error, count)
		for i := range count {
			path, d := row(i)
			job, e := writer.Set(bench.Raw.Doc(path), d)
			if e != nil {
				t.Fatal(e)
			}
			written[i] = func() error { _, e := job.Results(); return e }
		}
		writer.End()
		for _, wait := range written {
			if e := wait(); e != nil {
				t.Fatal(e)
			}
		}
	}
	index := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.calls.Add(1)
		raw, e := io.ReadAll(r.Body)
		if e != nil || r.URL.Path != "/multi_search" || r.Header.Get("X-TYPESENSE-API-KEY") != "test-index" || !strings.Contains(string(raw), f.uid) {
			t.Error("bad tenant search")
		}
		if strings.Contains(string(raw), `"collection":"conversations"`) {
			if _, e = fmt.Fprintf(w, `{"results":[{"hits":[{"document":{"id":"c","userId":%q,"title":"index-secret"}},{"document":{"id":"gone","userId":%q}},{"document":{"id":"foreign","userId":"wrong"}}]}]}`, f.uid, f.uid); e != nil {
				t.Error(e)
			}
			return
		}
		if !strings.Contains(string(raw), "canonical_memory_atoms") {
			t.Error("bad collection")
		}
		if _, e = fmt.Fprintf(w, `{"results":[{"hits":[{"document":{"memory_id":"m1","userId":%q,"content":"index-secret"}},{"document":{"memory_id":"gone","userId":%q}},{"document":{"memory_id":"locked","userId":%q}},{"document":{"memory_id":"m2","userId":"foreign"}}]}]}`, f.uid, f.uid, f.uid); e != nil {
			t.Error(e)
		}
	}))
	t.Cleanup(index.Close)
	client, err := httpx.New(index.URL, 1, 2*time.Second, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	f.b = &batch{mcpIndex: client}
	t.Cleanup(func() {
		if e := f.b.close(); e != nil {
			t.Error(e)
		}
	})
	server, err := f.b.server(t.Context(), options{mode: ModeReadOnly, names: []string{"mcp-hosted"}}, registeredUnits())
	if err != nil {
		t.Fatal(err)
	}
	f.h = server.Handler()
	f.pages = f.goPages()
	secret := fmt.Sprintf("%x", sha256.Sum256([]byte(f.uid)))[:32]
	f.key = "omi_mcp_" + secret
	scopes := []string{"conversations.read", "memories.read", "chat.read", "action_items.read", "screen_activity.read", "goals.read", "people.read"}
	f.write("mcp_api_keys/key", rpcDoc{"user_id": f.uid, "app_id": "app", "hashed_key": fmt.Sprintf("%x", sha256.Sum256([]byte(secret))), "explicit_scopes": true, "scopes": scopes})
	f.oauth = "omi_oat_" + f.uid
	grant := rpcDoc{"uid": f.uid, "client_id": "client", "id": f.uid, "resource": "https://api.omi.me/v1/mcp", "scopes": scopes, "status": "active", "revoked_at": nil}
	f.write("mcp_oauth_grants/"+f.uid, grant)
	grant["grant_id"] = f.uid
	grant["expires_at"] = time.Now().Add(time.Hour)
	f.write(fmt.Sprintf("mcp_oauth_access_tokens/%x", sha256.Sum256([]byte(f.oauth))), grant)
	return f
}

func (f *rpcFixture) post(key, path, body, accept string, status int) string {
	f.t.Helper()
	return f.send(f.h, key, path, body, accept, status)
}

func (f *rpcFixture) send(h http.Handler, key, path, body, accept string, status int) string {
	f.t.Helper()
	req := httptest.NewRequestWithContext(f.t.Context(), "POST", path, strings.NewReader(body))
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", accept)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != status {
		f.t.Fatalf("%d: %s", rec.Code, rec.Body.String())
	}
	if accept == "text/event-stream" && !strings.HasPrefix(rec.Header().Get("Content-Type"), accept) {
		f.t.Fatal("not SSE")
	}
	return rec.Body.String()
}

func (f *rpcFixture) call(key, tool, args string) string {
	f.t.Helper()
	return f.post(key, "/v1/mcp", toolCall(tool, args), "application/json", 200)
}

type pageGrants struct {
	mcpoauth.Storage
	allowed func() (bool, error)
}

func (g pageGrants) MemoryAccess(string, bool, bool) (bool, error) { return g.allowed() }

// goPages mounts every tool Go has a page for, also the ones the hosted server leaves to Python.
func (f *rpcFixture) goPages() http.Handler {
	f.t.Helper()
	product, err := f.b.mcpProduct()
	if err != nil {
		f.t.Fatal(err)
	}
	unit := mcpoauth.Unit(mcpoauth.Ports{Product: product, Store: func(ctx context.Context, c apix.Call, _ string) mcpoauth.Storage {
		return pageGrants{allowed: func() (bool, error) { return product.CanReadMemory(ctx, c) }}
	}})
	unit.Routes = slices.DeleteFunc(unit.Routes, func(r apix.Route) bool { return r.Method != http.MethodPost || r.Pattern != "/v1/mcp" })
	return f.mount(unit, apix.Config{}, prometheus.NewRegistry())
}

func (f *rpcFixture) mount(unit apix.Unit, cfg apix.Config, metrics *prometheus.Registry) http.Handler {
	f.t.Helper()
	auth := make(apix.Authenticators)
	f.b.configureMCPAuth(auth, []string{"mcp-hosted"})
	cfg.RequestScope = mcpScope(func(ctx context.Context, _, _ string) (context.Context, func(int)) { return ctx, func(int) {} })
	cfg.ActivityHook, cfg.Timeouts = apitest.IgnoreActivity, apix.DefaultTimeouts()
	cfg.MaxSeries, cfg.LogSalt = registrySeriesBudget, bytes.Repeat([]byte("s"), 32)
	server, err := apix.New(cfg, auth, f.b, f.b, metrics, clock.System{}, slog.Default())
	if err != nil {
		f.t.Fatal(err)
	}
	if err = server.Mount(unit); err != nil {
		f.t.Fatal(err)
	}
	return server.Handler()
}

// page asks Go's own page of a tool that the server leaves to Python.
func (f *rpcFixture) page(key, tool, args string) string {
	f.t.Helper()
	return f.send(f.pages, key, "/v1/mcp", toolCall(tool, args), "application/json", 200)
}

func toolCall(tool, args string) string {
	return fmt.Sprintf(`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":%q,"arguments":%s}}`, tool, args)
}

func TestMCPRPCTransport(t *testing.T) {
	f := newRPC(t)
	const list = `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`
	out := f.post(f.key, "/v1/mcp", list, "application/json", 200)
	var tools struct {
		Result struct {
			Tools []json.RawMessage `json:"tools"`
		} `json:"result"`
	}
	if json.Unmarshal([]byte(out), &tools) != nil || len(tools.Result.Tools) != 8 {
		t.Fatalf("registry: %s", out)
	}
	out = f.post(f.oauth, "/v1/mcp/sse", `{"jsonrpc":"2.0","id":"x","method":"initialize","params":{"protocolVersion":"2025-06-18"}}`, "text/event-stream", 200)
	if !strings.HasPrefix(out, "event: message\ndata: ") || !strings.Contains(out, "2025-06-18") || !strings.HasSuffix(out, "\n\n") {
		t.Fatal(out)
	}
	out = f.call(f.key, "create_memory", "{}")
	if !strings.Contains(out, "Unknown tool") {
		t.Fatal(out)
	}
	f.post(f.key, "/v1/mcp", `[{"jsonrpc":"2.0","method":"notifications/initialized"},{"jsonrpc":"2.0","method":"notifications/initialized"}]`, "application/json", 202)
	if n, _, err := f.b.redis.Get(t.Context(), "rl:mcp:sse:"+f.uid); err != nil || n != "5" {
		t.Fatalf("per-message count %q %v", n, err)
	}
	f.post("invalid", "/v1/mcp", list, "application/json", 401)
	if err := f.b.redis.SetEX(t.Context(), fmt.Sprintf("mcp:oauth:revoked:%x", sha256.Sum256([]byte(f.uid))), "1", time.Hour); err != nil {
		t.Fatal(err)
	}
	f.post(f.oauth, "/v1/mcp/sse", list, "application/json", 401)
}

func (f *rpcFixture) grant(app, key string) {
	entry := rpcDoc{"enabled": true, "default_read": true, "scopes": []string{"memories.read"}}
	f.write("users/"+f.uid+"/memory_control/app_key_memory_grants", rpcDoc{"grants": rpcDoc{"mcp": rpcDoc{"apps": rpcDoc{app: rpcDoc{"keys": rpcDoc{key: entry}}}}}})
}

func TestMCPRPCMemories(t *testing.T) {
	f := newRPC(t)
	const args = `{"query":"travel"}`
	prefix := "users/" + f.uid + "/memory_items/"
	now := time.Now().UTC()
	row := rpcDoc{"memory_id": "m1", "uid": f.uid, "visibility": "private", "version": 1, "tier": "short_term", "status": "active",
		"processing_state": "processed", "content": "authorized flight", "source_state": "active", "user_asserted": true,
		"sensitivity_labels": []string{}, "captured_at": now, "updated_at": now, "expires_at": now.Add(time.Hour)}
	f.write(prefix+"m1", row)
	row["memory_id"], row["content"], row["is_locked"] = "locked", "locked-secret", true
	f.write(prefix+"locked", row)
	row["memory_id"], row["content"], row["is_locked"], row["uid"] = "m2", "wrong-owner", false, "foreign"
	f.write(prefix+"m2", row)
	if out := f.page(f.key, "search_memories", args); !strings.Contains(out, "authorization_denied") || f.calls.Load() != 0 {
		t.Fatal(out)
	}
	f.grant("app", "key")
	for _, out := range []string{f.page(f.key, "search_memories", args), f.page(f.key, "get_memories", "{}")} {
		if !strings.Contains(out, "authorized flight") || strings.Contains(out, "secret") || strings.Contains(out, "wrong-owner") {
			t.Fatal(out)
		}
	}
	if out := f.page(f.oauth, "get_memories", "{}"); !strings.Contains(out, "authorization_denied") {
		t.Fatal(out)
	}
	f.grant("client", f.uid)
	if out := f.page(f.oauth, "get_memories", "{}"); !strings.Contains(out, "authorized flight") {
		t.Fatal(out)
	}
	f.write("users/"+f.uid, rpcDoc{"data_protection_level": "e2ee"})
	if out := f.page(f.oauth, "search_memories", `{"query":"flight"}`); !strings.Contains(out, "authorized flight") || f.calls.Load() != 1 {
		t.Fatal(out)
	}
	if out := f.page(f.key, "get_memories", "{}"); !strings.Contains(out, "authorization_denied") {
		t.Fatal(out)
	}
}

func TestMCPRPCConversations(t *testing.T) {
	f := newRPC(t)
	prefix := "users/" + f.uid + "/conversations/"
	now := time.Now().UTC()
	row := rpcDoc{"id": "a", "created_at": now, "status": "completed", "discarded": false, "data_protection_level": "standard",
		"structured":          rpcDoc{"title": "Paris", "category": "other", "overview": "summary", "events": []string{"private-event"}},
		"transcript_segments": []rpcDoc{{"text": "Private transcript", "start": 1.0, "end": 3.0, "is_user": true, "private": "never"}}}
	f.write(prefix+"a", row)
	row["id"], row["home_hidden"] = "hidden", true
	f.write(prefix+"hidden", row)
	row["id"], row["home_hidden"], row["is_locked"] = "b", false, true
	f.write(prefix+"b", row)
	row["id"], row["deleted"] = "deleted", true
	f.write(prefix+"deleted", row)
	out := f.page(f.key, "get_conversations", `{"limit":1}`)
	if strings.Contains(out, "Private transcript") || strings.Contains(out, "private-event") || !strings.Contains(out, "next_cursor") || !strings.Contains(out, "Paris") {
		t.Fatal(out)
	}
	if out = f.page(f.oauth, "get_conversation_by_id", `{"conversation_id":"a"}`); !strings.Contains(out, "Private transcript") || !strings.Contains(out, `"duration_seconds":3`) || strings.Contains(out, "never") {
		t.Fatal(out)
	}
	if out = f.page(f.key, "get_conversation_by_id", `{"conversation_id":"b"}`); !strings.Contains(out, "paid_plan_required") || strings.Contains(out, "Private transcript") {
		t.Fatal(out)
	}
	if out = f.page(f.key, "get_conversation_by_id", `{"conversation_id":"../b"}`); !strings.Contains(out, "invalid_arguments") {
		t.Fatal(out)
	}
	if out = f.page(f.key, "get_conversation_by_id", `{"conversation_id":"deleted"}`); !strings.Contains(out, "not_found") {
		t.Fatal(out)
	}
}

func rpcCursor(t *testing.T, out string) string {
	t.Helper()
	var page struct {
		Result struct {
			Content struct {
				Cursor string `json:"next_cursor"`
			} `json:"structuredContent"`
		} `json:"result"`
	}
	if json.Unmarshal([]byte(out), &page) != nil || page.Result.Content.Cursor == "" {
		t.Fatal(out)
	}
	return page.Result.Content.Cursor
}

func TestMCPRPCPaging(t *testing.T) {
	f := newRPC(t)
	const tool = "get_conversation_by_id"
	doc := "users/" + f.uid + "/conversations/c"
	row := rpcDoc{"id": "c", "created_at": time.Now().UTC(), "status": "completed", "discarded": false, "transcript_segments": []rpcDoc{{"text": "🌍bcdEFGH", "person_id": rpcDoc{"private": "internal"}}}}
	f.write(doc, row)
	first := f.page(f.key, tool, `{"conversation_id":"c","format":"segments","max_chars":4}`)
	if strings.Contains(first, "internal") || !strings.Contains(first, "🌍bcd") || strings.Contains(first, "EFGH") {
		t.Fatal(first)
	}
	cursor := rpcCursor(t, first)
	args := `{"conversation_id":"c","format":"segments","max_chars":%d,"cursor":%q,"offset":20}`
	if out := f.page(f.key, tool, fmt.Sprintf(args, 4, cursor)); !strings.Contains(out, "EFGH") || strings.Contains(out, "🌍bcd") {
		t.Fatal(out)
	}
	if out := f.page(f.key, tool, fmt.Sprintf(args, 5, cursor)); !strings.Contains(out, "invalid_arguments") {
		t.Fatal(out)
	}
	for field, val := range (rpcDoc{"recording": true, "discarded": true, "status": "failed", "pre_pairing_quarantined": true}) {
		old := row[field]
		row[field] = val
		f.write(doc, row)
		if out := f.page(f.key, tool, `{"conversation_id":"c"}`); !strings.Contains(out, "not_found") || strings.Contains(out, "EFGH") {
			t.Fatal(field, out)
		}
		row[field] = old
	}
}

func TestMCPRPCMemoryPolicyAndPaging(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	now := time.Now().UTC()
	for i, key := range []string{"a", "b", "hidden", "restricted", "rejected", "quarantine", "locked"} {
		row := rpcDoc{"memory_id": key, "uid": f.uid, "visibility": "private", "version": 1, "tier": "short_term", "status": "active",
			"processing_state": "processed", "content": "allowed " + key, "source_state": "active", "user_asserted": true,
			"sensitivity_labels": []string{}, "captured_at": now, "updated_at": now.Add(-time.Duration(i) * time.Second), "expires_at": now.Add(time.Hour)}
		row["captured_at"] = now.Add(-time.Hour)
		if i >= 2 {
			row["content"] = "forbidden value"
		}
		switch key {
		case "locked":
			row["promotion"] = rpcDoc{"is_locked": true}
		case "hidden":
			row["promotion"] = rpcDoc{"chat_deleted": true}
		case "restricted":
			row["sensitivity_labels"] = []string{"financial"}
		case "rejected":
			row["promotion"] = rpcDoc{"user_review": false}
		case "quarantine":
			row["promotion"] = rpcDoc{"pre_pairing_quarantined": true}
		}
		f.write("users/"+f.uid+"/memory_items/"+key, row)
	}
	// Every restricted label, typed by the owner or not: MCP never lists one, whatever the caller asks for.
	for i, label := range []string{"credential", "secret", "financial", "health", "intimate", "minor", "minors", "workplace_confidential", "identity_authentication"} {
		f.write("users/"+f.uid+"/memory_items/restricted-"+label, rpcDoc{"memory_id": "restricted-" + label, "uid": f.uid, "visibility": "private",
			"version": 1, "tier": "short_term", "status": "active", "processing_state": "processed", "content": "forbidden value", "source_state": "active",
			"user_asserted": i%2 == 0, "sensitivity_labels": []string{label}, "captured_at": now.Add(-time.Hour), "updated_at": now, "expires_at": now.Add(time.Hour)})
	}
	for _, out := range []string{f.page(f.key, "get_memories", "{}"), f.page(f.key, "get_memories", `{"include_sensitive":true}`), f.page(f.key, "search_memories", `{"query":"forbidden"}`)} {
		if strings.Contains(out, "forbidden value") || strings.Contains(out, "isError") {
			t.Fatal(out)
		}
	}
	first := f.page(f.key, "get_memories", `{"sort":"updated_desc","limit":1}`)
	if !strings.Contains(first, "allowed a") || strings.Contains(first, "allowed b") {
		t.Fatal(first)
	}
	next := f.page(f.key, "get_memories", fmt.Sprintf(`{"sort":"updated_desc","limit":1,"cursor":%q}`, rpcCursor(t, first)))
	if !strings.Contains(next, "allowed b") || strings.Contains(next, "allowed a") {
		t.Fatal(next)
	}
}

func TestMCPRPCTombstoneAndProtection(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	for i, id := range []string{"deleted", "protected", "live"} {
		row := rpcDoc{"id": id, "created_at": now.Add(-time.Duration(i) * time.Second), "status": "completed", "discarded": false, "structured": rpcDoc{"title": "title-" + id}, "transcript_segments": []rpcDoc{{"text": "private text"}}}
		if id == "protected" {
			row["data_protection_level"] = "e2ee"
		}
		f.write(root+"conversations/"+id, row)
	}
	f.write(root+"deleted_conversations/deleted", rpcDoc{"deleted_at": now})
	out := f.page(f.key, "get_conversations", `{"limit":1}`)
	if !strings.Contains(out, "title-live") || strings.Contains(out, "title-deleted") || strings.Contains(out, "title-protected") {
		t.Fatal(out)
	}
	for id, code := range map[string]string{"deleted": "not_found", "protected": "unavailable"} {
		out = f.page(f.oauth, "get_conversation_by_id", fmt.Sprintf(`{"conversation_id":%q}`, id))
		if !strings.Contains(out, code) || strings.Contains(out, "private text") {
			t.Fatal(out)
		}
	}
}

func TestMCPRPCReviewArchive(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	now := time.Now().UTC().Truncate(time.Second)
	for _, id := range []string{"review", "archive"} {
		f.write("users/"+f.uid+"/memory_items/"+id, rpcDoc{"memory_id": id, "uid": f.uid, "visibility": "private", "version": 1, "tier": "archive", "status": "active", "processing_state": "processed", "content": "decision " + id, "source_state": "active", "user_asserted": true, "sensitivity_labels": []string{}, "captured_at": now, "updated_at": now, "promotion": rpcDoc{"route": id}})
	}
	args := fmt.Sprintf(`{"updated_after":%q}`, now.Format(time.RFC3339))
	for _, flag := range []string{"true", "off"} {
		t.Setenv("MEMORY_UNDECIDED_VISIBLE", flag)
		for _, out := range []string{f.page(f.key, "get_memories", args), f.page(f.key, "search_memories", `{"query":"decision"}`)} {
			if strings.Contains(out, "decision archive") || strings.Contains(out, "isError") || strings.Contains(out, "decision review") != (flag == "true") {
				t.Fatal(flag, out)
			}
			if flag == "true" && strings.Contains(out, "returned_count") && !strings.Contains(out, `"memory_tier":"short_term"`) {
				t.Fatal(out)
			}
		}
	}
}

// Without Python behind it the server neither offers one of these tools nor answers it.
func TestMCPReadOnlyHasNoHeldTool(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	f.grant("client", f.uid)
	list := f.post(f.key, "/v1/mcp", `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`, "application/json", 200)
	for _, tool := range heldTools {
		if strings.Contains(list, fmt.Sprintf(`"name":%q`, tool)) {
			t.Error("offered", tool)
		}
		for _, key := range []string{f.key, f.oauth} {
			if out := f.call(key, tool, `{"query":"q","conversation_id":"c","conversation_ids":["c"]}`); !strings.Contains(out, "Unknown tool: "+tool) {
				t.Error(tool, out)
			}
		}
	}
	if f.calls.Load() != 0 {
		t.Error("asked the search index for a tool it does not serve")
	}
}
