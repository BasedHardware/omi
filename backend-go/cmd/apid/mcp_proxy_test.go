package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (f *rpcFixture) routed(t *testing.T, send uploadTransport) *prometheus.Registry {
	t.Helper()
	t.Setenv("APID_MCP_FALLBACK_ORIGIN", "https://"+integrationHost)
	t.Setenv("OMI_PINECONE_ENABLED", "false")
	opts := options{mode: ModeRoutes, names: []string{"mcp-hosted"}}
	f.b.mode = opts.mode
	unit, err := f.b.mcpHosted()
	if err != nil {
		t.Fatal(err)
	}
	metrics := prometheus.NewRegistry()
	auth := make(apix.Authenticators)
	f.b.configureMCPAuth(auth, opts.names)
	cfg := apix.Config{RequestScope: mcpScope(func(ctx context.Context, _, _ string) (context.Context, func(int)) { return ctx, func(int) {} }), ActivityHook: apitest.IgnoreActivity, Timeouts: apix.DefaultTimeouts(), MaxSeries: registrySeriesBudget, LogSalt: bytes.Repeat([]byte("s"), 32)}
	if err = configureMCPProxy(&cfg, opts, metrics, send); err != nil {
		t.Fatal(err)
	}
	server, err := apix.New(cfg, auth, f.b, f.b, metrics, clock.System{}, slog.Default())
	if err != nil {
		t.Fatal(err)
	}
	if err = server.Mount(unit); err != nil {
		t.Fatal(err)
	}
	f.h = server.Handler()
	return metrics
}

const mcpMutation = `{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"create_memory","arguments":{"content":"private-text"}}}`
const mixedMCPBatch = `[ {"jsonrpc":"2.0","id":1,"method":"ping"}, ` + mcpMutation + ` ]`

func TestMCPPostOneAdmission(t *testing.T) {
	f := newRPC(t)
	sent := 0
	metrics := f.routed(t, func(r *http.Request) (*http.Response, error) {
		sent++
		raw, err := io.ReadAll(r.Body)
		if err != nil || r.Header.Get("Authorization") != "Bearer "+f.oauth || string(raw) != mixedMCPBatch && string(raw) != mcpMutation && !bytes.Contains(raw, []byte("private-name")) {
			t.Fatal("changed credential or request")
		}
		if until, ok := r.Context().Deadline(); !ok || time.Until(until) > 120*time.Second || time.Until(until) < 115*time.Second {
			t.Fatal("fallback lost the incumbent HTTP budget")
		}
		if sent > 1 {
			return incumbentReply(401, "revoked"), nil
		}
		return incumbentReply(200, "entire batch"), nil
	})
	if got := f.post(f.oauth, "/v1/mcp", mixedMCPBatch, "application/json", 200); got != "entire batch" {
		t.Fatal(got)
	}
	if _, found, err := f.b.redis.Get(t.Context(), "rl:mcp:sse:"+f.uid); err != nil || found {
		t.Fatal("mixed batch spent a Go slot", err)
	}
	const list = `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`
	if got := f.post(f.oauth, "/v1/mcp/sse", list, "application/json", 200); strings.Contains(got, `"name":"create_memory"`) || !strings.Contains(got, `"name":"get_conversations"`) {
		t.Fatal("scope filter")
	}
	secret := strings.TrimPrefix(f.key, "omi_mcp_")
	f.write("mcp_api_keys/key", rpcDoc{"user_id": f.uid, "app_id": "app", "hashed_key": fmt.Sprintf("%x", sha256.Sum256([]byte(secret))), "explicit_scopes": true, "scopes": []string{"memories.write", "conversations.read"}})
	if got := f.post(f.key, "/v1/mcp", list, "application/json", 200); !strings.Contains(got, `"name":"create_memory"`) || strings.Contains(got, `"name":"process_recent_conversations"`) {
		t.Fatal("missing scope-visible Python tools or advertised disabled tool")
	}
	if got := f.call(f.oauth, "get_goals", "{}"); !strings.Contains(got, `"result"`) {
		t.Fatal(got)
	}
	if err := f.b.redis.SetEX(t.Context(), fmt.Sprintf("mcp:oauth:revoked:%x", sha256.Sum256([]byte(f.uid))), "1", time.Hour); err != nil {
		t.Fatal(err)
	}
	f.post(f.oauth, "/v1/mcp", list, "application/json", 401)
	for _, raw := range []string{mcpMutation, `{"method":"private-name","id":"private-text"}`} {
		if got := f.post(f.oauth, "/v1/mcp/sse", raw, "application/json", 401); got != "revoked" {
			t.Fatal(got)
		}
	}
	if sent != 3 {
		t.Fatal(sent)
	}
	assertMCPMetrics(t, metrics)
}

func assertMCPMetrics(t *testing.T, metrics *prometheus.Registry) {
	t.Helper()
	families, err := metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]float64{"fallback/create_memory/batch_python_tool": 1, "native/tools/list/protocol": 3, "native/get_goals/read": 1, "fallback/create_memory/python_tool": 1, "fallback/unknown/unknown_method": 1}
	for _, family := range families {
		if family.GetName() != "omi_apid_mcp_post_dispatch_total" {
			continue
		}
		for _, m := range family.Metric {
			labels := map[string]string{}
			for _, label := range m.Label {
				labels[label.GetName()] = label.GetValue()
			}
			key := labels["destination"] + "/" + labels["tool"] + "/" + labels["reason"]
			if len(labels) != 3 || want[key] != m.GetCounter().GetValue() {
				t.Fatal("unexpected counter", key)
			}
			delete(want, key)
		}
	}
	if len(want) != 0 {
		t.Fatal(want)
	}
}

func TestMCPPostPinnedOrigin(t *testing.T) {
	var cfg apix.Config
	opts := options{mode: ModeRoutes, names: []string{"mcp-hosted"}}
	tr := singleUseTransport()
	if !tr.DisableKeepAlives || !tr.DisableCompression || tr.Protocols.HTTP2() || !tr.Protocols.HTTP1() || tr.Proxy != nil {
		t.Fatal("transport can reuse connections, negotiate HTTP/2, or use a proxy")
	}
	for _, origin := range []string{"", "https://api.omi.me", "http://" + integrationHost, "https://" + integrationHost + "@other.invalid", "https://" + integrationHost + "/v1/mcp"} {
		t.Setenv("APID_MCP_FALLBACK_ORIGIN", origin)
		if configureMCPProxy(&cfg, opts, prometheus.NewRegistry(), tr) == nil || cfg.MCPFallback != nil {
			t.Fatal("untrusted origin accepted")
		}
	}
	opts.mode = ModeReadOnly
	if err := configureMCPProxy(&cfg, opts, prometheus.NewRegistry(), tr); err != nil || cfg.MCPFallback != nil {
		t.Fatal("read-only mode enabled proxy")
	}
}

func TestMCPPostNoReplay(t *testing.T) {
	for _, code := range []int{0, 101, 307, 308, 503} {
		attempts := 0
		handler := integrationProxy(uploadTransport(func(r *http.Request) (*http.Response, error) {
			attempts++
			if r.GetBody != nil || r.Header.Get("Idempotency-Key") != "opaque" {
				t.Fatal("replayable or lost key")
			}
			if code == 0 {
				return nil, errors.New("private upstream failure")
			}
			resp := incumbentReply(code, "upstream")
			if code != 503 {
				resp.Header.Set("Location", "https://api.omi.me/v1/mcp")
			}
			return resp, nil
		}))
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/mcp", strings.NewReader(mcpMutation))
		req.Header.Set("Idempotency-Key", "opaque")
		rec := httptest.NewRecorder()
		rec.Header().Set("Access-Control-Allow-Origin", "https://allowed.example")
		handler.ServeHTTP(rec, req)
		if code != 503 && rec.Header().Get("Access-Control-Allow-Origin") != "https://allowed.example" {
			t.Fatal("lost CORS on a local error", code)
		}
		if attempts != 1 || rec.Header().Get("Location") != "" || code == 503 && rec.Code != 503 || code != 503 && (rec.Code != 502 || rec.Body.Len() != 0) {
			t.Fatal(code, attempts, rec.Code, rec.Body.String())
		}
	}
}

func TestMCPPostRejectAmbiguousHeaders(t *testing.T) {
	handler := integrationProxy(uploadTransport(func(*http.Request) (*http.Response, error) {
		t.Fatal("forwarded ambiguous request")
		return nil, errors.New("unexpected")
	}))
	for _, header := range []http.Header{{"Authorization": {"Bearer a", "Bearer b"}}, {"Connection": {"keep-alive, aUthOrization"}}, {"Connection": {"Mcp-Method"}}, {"Upgrade": {"websocket"}}} {
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/mcp", strings.NewReader(mcpMutation))
		req.Header = header
		rec := httptest.NewRecorder()
		handler.ServeHTTP(rec, req)
		if rec.Code != 400 {
			t.Fatal(rec.Code)
		}
	}
}

func TestMCPPostStreamsSSE(t *testing.T) {
	f := newRPC(t)
	reader, writer := io.Pipe()
	defer closeMCPStream(t, reader)
	f.routed(t, func(r *http.Request) (*http.Response, error) {
		checkForwardedMCP(t, r)
		resp := incumbentReply(200, "")
		resp.Body = reader
		resp.ContentLength = -1
		resp.Header = http.Header{"Content-Type": {"text/event-stream"}, "Mcp-Session-Id": {"response-session"}, "Connection": {"X-Drop"}, "X-Drop": {"private"}}
		return resp, nil
	})
	server := httptest.NewServer(f.h)
	defer server.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, server.URL+"/v1/mcp/sse?x=1&x=%2B", strings.NewReader(mcpMutation))
	if err != nil {
		t.Fatal(err)
	}
	req.Header = http.Header{"Authorization": {"Bearer caller"}, "Mcp-Session-Id": {"client-session"}, "Mcp-Method": {"tools/call"}, "Accept": {"text/event-stream"}, "Content-Type": {"application/json"}, "Connection": {"X-Drop"}, "X-Drop": {"private"}, "X-Forwarded-Host": {"api.omi.me"}, "X-Serverless-Authorization": {"discard"}}
	go func() {
		if _, e := io.WriteString(writer, "data: first\n\n"); e != nil {
			t.Error(e)
		}
	}()
	defer closeMCPStream(t, writer)
	resp, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer closeMCPStream(t, resp.Body)
	line, err := bufio.NewReader(resp.Body).ReadString('\n')
	if err != nil || line != "data: first\n" || resp.Header.Get("Mcp-Session-Id") != "response-session" || resp.Header.Get("X-Drop") != "" {
		t.Fatal(line, err, resp.Status)
	}
}

func checkForwardedMCP(t *testing.T, r *http.Request) {
	t.Helper()
	raw, err := io.ReadAll(r.Body)
	if err != nil || string(raw) != mcpMutation || r.Method != http.MethodPost || r.Host != integrationHost || r.URL.String() != "https://"+integrationHost+"/v1/mcp/sse?x=1&x=%2B" {
		t.Error("changed destination or body")
	}
	for key, want := range map[string]string{"Authorization": "Bearer caller", "Mcp-Session-Id": "client-session", "Mcp-Method": "tools/call", "Accept": "text/event-stream", "Content-Type": "application/json", "X-Drop": "", "X-Forwarded-Host": "", "X-Serverless-Authorization": ""} {
		if r.Header.Get(key) != want {
			t.Error("unexpected forwarded header", key)
		}
	}
}

func closeMCPStream(t *testing.T, c io.Closer) {
	t.Helper()
	if err := c.Close(); err != nil {
		t.Error(err)
	}
}

func TestMCPPostBodyBoundAndCancellation(t *testing.T) {
	f := newRPC(t)
	attempts := 0
	f.routed(t, func(r *http.Request) (*http.Response, error) {
		attempts++
		<-r.Context().Done()
		return nil, r.Context().Err()
	})
	f.post(f.key, "/v1/mcp", mcpMutation+strings.Repeat(" ", 1<<20), "application/json", 413)
	if attempts != 0 {
		t.Fatal("forwarded oversized request")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 100*time.Millisecond)
	defer cancel()
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/v1/mcp", strings.NewReader(mcpMutation))
	rec := httptest.NewRecorder()
	f.h.ServeHTTP(rec, req)
	if attempts != 1 || rec.Code != 504 {
		t.Fatal(attempts, rec.Code)
	}
}

// Python owns relevance ranking for these two searches (#29805). Served from Go
// they would sort newest first, so the caller must get Python's whole reply.
func TestMCPPostForwardsRankedSearch(t *testing.T) {
	for _, tc := range []struct {
		setting string
		forward bool
	}{{"", true}, {"true", true}, {"unknown", true}, {" OFF ", false}, {"false", false}, {"0", false}, {"no", false}} {
		t.Run(tc.setting, func(t *testing.T) {
			t.Setenv("APID_MCP_FALLBACK_ORIGIN", "https://"+integrationHost)
			t.Setenv("OMI_PINECONE_ENABLED", "false")
			t.Setenv("OMI_GO_MCP_SEARCH_FORWARD", tc.setting)
			sent := ""
			var cfg apix.Config
			err := configureMCPProxy(&cfg, options{mode: ModeRoutes, names: []string{"mcp-hosted"}}, prometheus.NewRegistry(), uploadTransport(func(r *http.Request) (*http.Response, error) {
				raw, err := io.ReadAll(r.Body)
				sent = string(raw)
				return incumbentReply(200, "ranked by python"), err
			}))
			if err != nil {
				t.Fatal(err)
			}
			for tool, forward := range map[string]bool{"search_conversations": tc.forward, "search_memories": tc.forward, "search_transcripts": false, "search_action_items": false, "search_x_posts": false, "get_conversations": false} {
				single := fmt.Sprintf(`{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":%q,"arguments":{"query":"Q3 budget"}}}`, tool)
				for _, body := range []string{single, `[{"jsonrpc":"2.0","id":2,"method":"ping"},` + single + `]`} {
					handler := cfg.MCPFallback([]byte(body))
					if (handler != nil) != forward {
						t.Fatalf("%s forwarded=%t, want %t", tool, handler != nil, forward)
					}
					if !forward {
						continue
					}
					rec := httptest.NewRecorder()
					handler.ServeHTTP(rec, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/mcp", strings.NewReader(body)))
					if rec.Code != 200 || rec.Body.String() != "ranked by python" || sent != body {
						t.Fatal(tool, rec.Code, rec.Body.String(), sent)
					}
				}
			}
		})
	}
}
