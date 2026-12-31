package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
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

// A forwarded search must reach backend-integration itself. The public host
// weights POST /v1/mcp back to apid, so a caller-chosen host would loop. The
// request crosses real sockets: hops counts entries to apid, dialed records
// where the proxy actually connects.
func TestMCPPostSearchForwardNeverReentersApid(t *testing.T) {
	f := newRPC(t)
	t.Setenv("OMI_GO_MCP_SEARCH_FORWARD", "")
	var hops atomic.Int32
	type arrival struct{ host, uri, auth, session, forwarded, body string }
	arrivals, dialed := make(chan arrival, 1), make(chan string, 1)
	incumbent := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		arrivals <- arrival{r.Host, r.RequestURI, strings.Join(r.Header.Values("Authorization"), "|"), r.Header.Get("Mcp-Session-Id"), r.Header.Get("X-Forwarded-Host") + r.Header.Get("Forwarded"), string(raw)}
		if _, err = io.WriteString(w, "ranked by python"); err != nil {
			t.Error(err)
		}
	}))
	defer incumbent.Close()
	roots := x509.NewCertPool()
	roots.AddCert(incumbent.Certificate())
	direct := singleUseTransport()
	direct.TLSClientConfig = &tls.Config{RootCAs: roots, ServerName: "example.com", MinVersion: tls.VersionTLS12}
	direct.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		dialed <- addr
		return new(net.Dialer).DialContext(ctx, network, incumbent.Listener.Addr().String())
	}
	f.routed(t, direct.RoundTrip)
	apid := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hops.Add(1)
		f.h.ServeHTTP(w, r)
	}))
	defer apid.Close()
	// Going through apid as an HTTP proxy puts an absolute public URL on the
	// request line and the public name in Host.
	front, err := url.Parse(apid.URL)
	if err != nil {
		t.Fatal(err)
	}
	client := &http.Client{Transport: &http.Transport{Proxy: http.ProxyURL(front), DisableKeepAlives: true}, Timeout: 10 * time.Second}
	send := func(path, credential, body string) (int, string) {
		t.Helper()
		req, e := http.NewRequestWithContext(t.Context(), http.MethodPost, "http://api.omi.me"+path, strings.NewReader(body))
		if e != nil {
			t.Fatal(e)
		}
		req.Header = http.Header{"Authorization": {credential}, "Content-Type": {"application/json"}, "Mcp-Session-Id": {"client-session"}, "X-Forwarded-Host": {"api.omi.me"}, "Forwarded": {"host=api.omi.me"}}
		resp, e := client.Do(req)
		if e != nil {
			t.Fatal(e)
		}
		defer closeMCPStream(t, resp.Body)
		reply, e := io.ReadAll(resp.Body)
		if e != nil {
			t.Fatal(e)
		}
		return resp.StatusCode, string(reply)
	}

	// An API key, an OAuth token and an account Go has never seen. Go must not
	// authenticate, normalize or swap any of them: Python derives the account.
	credentials := []string{"Bearer " + f.key, "Bearer " + f.oauth, "bearer omi_mcp_another-account"}
	const read = `{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_goals","arguments":{}}}`
	sent := int32(0)
	for _, tool := range []string{"search_conversations", "search_memories"} {
		single := fmt.Sprintf(`{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":%q,"arguments":{"query":"Q3 budget"}}}`, tool)
		for _, body := range []string{single, "[" + single + "]", "[ " + read + ", " + single + " ]", "[" + single + "," + read + "]"} {
			for _, credential := range credentials {
				for _, path := range []string{"/v1/mcp", "/v1/mcp/sse?x=1&x=%2B"} {
					if status, reply := send(path, credential, body); status != http.StatusOK || reply != "ranked by python" {
						t.Fatal(tool, path, status, reply)
					}
					sent++
					if addr := <-dialed; addr != integrationHost+":443" {
						t.Fatal("dialed", addr)
					}
					if got, want := <-arrivals, (arrival{integrationHost, path, credential, "client-session", "", body}); got != want {
						t.Fatalf("incumbent received %+v, want %+v", got, want)
					}
					if hops.Load() != sent || len(dialed) != 0 || len(arrivals) != 0 {
						t.Fatal("request re-entered apid or was sent twice", hops.Load(), sent)
					}
				}
			}
		}
	}
	// Go did no part of the work: no rate slot for the account, no index query.
	if _, found, e := f.b.redis.Get(t.Context(), "rl:mcp:sse:"+f.uid); e != nil || found || f.calls.Load() != 0 {
		t.Fatal("Go admitted a forwarded search", found, f.calls.Load(), e)
	}
}

func TestMCPRoutedEventDiscovery(t *testing.T) {
	f := newRPC(t)
	f.routed(t, func(*http.Request) (*http.Response, error) {
		t.Fatal("forwarded discovery")
		return nil, errors.New("unexpected fallback")
	})
	grant := rpcDoc{"uid": f.uid, "client_id": "omi-chatgpt-prod", "id": f.uid, "resource": "https://api.omi.me/v1/mcp", "scopes": []string{"chat.read"}, "status": "active", "revoked_at": nil}
	f.write("mcp_oauth_grants/"+f.uid, grant)
	grant["grant_id"] = f.uid
	grant["expires_at"] = time.Now().Add(time.Hour)
	f.write(fmt.Sprintf("mcp_oauth_access_tokens/%x", sha256.Sum256([]byte(f.oauth))), grant)
	const handshake = `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"clientInfo":{"name":"openai-mcp"}}}`
	const list = `{"jsonrpc":"2.0","id":2,"method":"events/list"}`
	for _, path := range []string{"/v1/mcp", "/v1/mcp/sse"} {
		if got := f.post(f.oauth, path, handshake, "application/json", 200); !strings.Contains(got, "io.modelcontextprotocol/events") {
			t.Fatal("missing event capability")
		}
		if got := f.post(f.oauth, path, list, "text/event-stream", 200); !strings.Contains(got, "button.pressed") {
			t.Fatal(got)
		}
		if got := f.post(f.key, path, handshake, "application/json", 200); strings.Contains(got, "io.modelcontextprotocol/events") {
			t.Fatal("trusted clientInfo")
		}
		if got := f.post(f.key, path, list, "application/json", 200); !strings.Contains(got, "Method not found: events/list") {
			t.Fatal(got)
		}
	}
	grant["status"] = "revoked"
	f.write("mcp_oauth_grants/"+f.uid, grant)
	f.post(f.oauth, "/v1/mcp", list, "application/json", 401)
}
