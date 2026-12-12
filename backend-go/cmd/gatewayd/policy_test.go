package main

import (
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders/providertest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const structured = `{"model":"omi:auto:chat-structured","messages":[{"role":"user","content":"hi"}],"max_completion_tokens":32}`

func compiledRig(t *testing.T, transport http.RoundTripper, script ...providertest.Reply) rig {
	t.Helper()
	bench := docstoretest.Open(t)
	provider := providertest.Start(t, providertest.Reply{Status: 200, Body: providertest.ChatCompletion}, script...)
	values := validEnv()
	values["OPENAI_BASE_URL"] = provider.URL + "/v1"
	values["OPENAI_API_KEY"] = "test-provider-key"
	values["OMI_LLM_GATEWAY_SERVICE_TOKEN"] = testToken
	values["LLM_GATEWAY_ACCOUNTING_ENABLED"] = "true"
	cfg, err := readConfig(env(values))
	if err != nil {
		t.Fatal(err)
	}
	// Test-only primary for the compiled desktop fallback chain.
	cfg.providers.Endpoints["gemini"] = cfg.providers.Endpoints["openai"]
	client := providerClient()
	if transport != nil {
		client.Transport = transport
	}
	registry := prometheus.NewRegistry()
	unit, err := mountGateway(cfg, bench.Store, client, clock.System{}, registry)
	if err != nil {
		t.Fatal(err)
	}
	shell, err := apix.New(cfg.shell, make(apix.Authenticators), unused{}, unused{}, registry, clock.System{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	if err := shell.Mount(unit); err != nil {
		t.Fatal(err)
	}
	server := httptest.NewServer(shell.Handler())
	t.Cleanup(server.Close)
	return rig{t: t, url: server.URL, provider: provider, bench: bench}
}

func TestCompiledShellRejectsInvalidCredentialsBeforeDispatch(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil)
	for _, tc := range []struct {
		header, value string
		status        int
	}{
		{"Authorization", "Bearer wrong", http.StatusUnauthorized},
		{"X-Omi-Byok-OpenAI-Key", "synthetic", http.StatusForbidden},
		{"x-omi-byok-Gemini-key", "synthetic", http.StatusForbidden},
		{"X-Omi-Byok-New-Provider-Key", "synthetic", http.StatusForbidden},
	} {
		got := g.do(http.MethodPost, "/v1/chat/completions", structured, tc.header, tc.value)
		if got.status != tc.status || len(g.provider.Calls()) != 0 || g.ledgerSize() != 0 {
			t.Fatalf("%s: response %+v, expected %d and no dispatch", tc.header, got, tc.status)
		}
	}
}

type closeFaultTransport struct{}
type closeFaultBody struct{ io.ReadCloser }

func (closeFaultTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	response, err := http.DefaultTransport.RoundTrip(req)
	if err == nil {
		response.Body = closeFaultBody{response.Body}
	}
	return response, err
}

func (b closeFaultBody) Close() error {
	return errors.Join(b.ReadCloser.Close(), errors.New("synthetic close failure"))
}

func TestCompiledCompletionPricedOnceDespiteCloseError(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, closeFaultTransport{})
	got := g.do("POST", "/v1/chat/completions", structured, "X-Omi-Request-Id", reqA)
	calls := g.provider.Calls()
	want := strings.Replace(providertest.ChatCompletion, "provider-model", "omi:auto:chat-structured", 1)
	if got.status != 200 || got.body != want || len(calls) != 1 || !strings.Contains(calls[0].Body, `"model":"gpt-6-luna"`) || !strings.Contains(calls[0].Body, `"max_completion_tokens":32`) {
		t.Fatalf("completion %+v calls %+v", got, calls)
	}
	entries := g.attempts(reqA)
	// 11 input tokens at $0.10/M and 7 output at $0.60/M round to 5 micro-USD.
	if len(entries) != 1 || entries[0]["rate_card_id"] != "openai.gpt-6-luna.2026-09-22" || entries[0]["estimated_cost_micro_usd"] != int64(5) || entries[0]["total_tokens"] != int64(18) {
		t.Fatalf("ledger %+v", entries)
	}
}

func TestCompiledFallbackAndKeyedCap(t *testing.T) {
	t.Parallel()
	outage := providertest.Reply{Status: 503, Body: "{}"}
	g := compiledRig(t, nil, outage)
	body := strings.Replace(structured, "chat-structured", "desktop-vertex-flash", 1)
	got := g.do("POST", "/v1/chat/completions", body, "X-Omi-Request-Id", reqA)
	entries := g.attempts(reqA)
	if got.status != 200 || len(g.provider.Calls()) != 2 || len(entries) != 2 || entries[0]["cost_status"] != "indeterminate" || entries[1]["fallback_reason"] != "provider_5xx_omi_paid" || entries[0]["provider"] != "gemini" || entries[1]["provider"] != "openai" || entries[1]["outcome"] != "success" {
		t.Fatalf("fallback %+v ledger %+v", got, entries)
	}
	capped := compiledRig(t, nil, outage)
	got = capped.do("POST", "/v1/chat/completions/operations", structured, "Idempotency-Key", keyA)
	if got.status < 400 || len(capped.provider.Calls()) != 1 || capped.ledgerSize() != 1 {
		t.Fatalf("keyed %+v calls %+v", got, capped.provider.Calls())
	}
}

func TestCompiledOwnerlessAndUnknown(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil)
	unknown := strings.Replace(structured, "chat-structured", "unknown-lane", 1)
	if got := g.do("POST", "/v1/chat/completions", unknown); got.status != 404 || len(g.provider.Calls()) != 0 || g.ledgerSize() != 0 {
		t.Fatalf("unknown %+v", got)
	}
	body := strings.Replace(structured, `"messages"`, `"prompt_cache_key":"shared","messages"`, 1)
	got := g.do("POST", "/v1/chat/completions", body, "X-Omi-User-Uid", "", "X-Omi-Request-Id", reqA)
	entries := g.attempts(reqA)
	calls := g.provider.Calls()
	if got.status != 200 || len(calls) != 1 || strings.Contains(calls[0].Body, "prompt_cache_key") || !strings.Contains(calls[0].Body, `"prompt_cache_options":{"mode":"explicit","ttl":"30m"}`) || len(entries) != 1 || entries[0]["user_uid"] != nil {
		t.Fatalf("ownerless %+v calls %+v", got, calls)
	}
}

func TestCompiledScopedFlex(t *testing.T) {
	t.Parallel()
	body := strings.Replace(structured, "chat-structured", "conv-structure", 1)
	for _, tc := range []struct {
		name     string
		reply    providertest.Reply
		standard bool
	}{
		{"unbilled", providertest.Reply{Status: 429, Body: "{}", Header: map[string]string{"Retry-After": "120"}}, true},
		{"usage", providertest.Reply{Status: 429, Body: `{"usage":{"prompt_tokens":1}}`}, false},
		{"timeout", providertest.Reply{Status: 408, Body: "{}"}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			g := compiledRig(t, nil, tc.reply)
			got := g.do("POST", "/v1/chat/completions", body, "X-Omi-Background-Flex-Budget-Ms", "60000")
			calls := g.provider.Calls()
			if len(calls) == 0 || !strings.Contains(calls[0].Body, `"service_tier":"flex"`) || len(calls) != g.ledgerSize() {
				t.Fatalf("Flex %+v calls %+v", got, calls)
			}
			if tc.standard {
				if len(calls) != 2 || strings.Contains(calls[1].Body, "service_tier") || got.status != 200 {
					t.Fatalf("Standard %+v calls %+v", got, calls)
				}
			} else if len(calls) != 1 || got.status < 400 {
				t.Fatalf("terminal %+v calls %+v", got, calls)
			}
		})
	}
}

func TestCompiledCallerDeadline(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil, providertest.Reply{Status: 200, Body: providertest.ChatCompletion, Delay: 2 * time.Second})
	body := strings.Replace(structured, "chat-structured", "conversation-v3-live-title", 1)
	got := g.do("POST", "/v1/chat/completions", body, "X-Omi-Background-Flex-Budget-Ms", "200")
	if got.status < 500 || len(g.provider.Calls()) != 1 {
		t.Fatalf("deadline %+v calls %+v", got, g.provider.Calls())
	}
}

func TestCompiledCloseErrorDoesNotAdvanceToFallback(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, closeFaultTransport{})
	body := strings.Replace(structured, "chat-structured", "desktop-vertex-flash", 1)
	got := g.do("POST", "/v1/chat/completions", body, "X-Omi-Request-Id", reqA)
	ledger := g.attempts(reqA)
	if got.status != 200 || len(g.provider.Calls()) != 1 || len(ledger) != 1 || ledger[0]["provider"] != "gemini" || ledger[0]["outcome"] != "success" {
		t.Fatalf("close %+v ledger %+v", got, ledger)
	}
}

func TestCompiledEmbeddings(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil, providertest.Reply{Status: 200, Body: providertest.Embeddings})
	got := g.do("POST", "/v1/embeddings", `{"model":"omi:auto:openai-embeddings","input":"test"}`, "X-Omi-Request-Id", reqA)
	ledger := g.attempts(reqA)
	calls := g.provider.Calls()
	if got.status != 200 || got.body != providertest.Embeddings || len(calls) != 1 || calls[0].Path != "/v1/embeddings" || len(ledger) != 1 || ledger[0]["configured_model"] != "text-embedding-3-large" || ledger[0]["cost_status"] != "estimated" {
		t.Fatalf("embeddings %+v ledger %+v", got, ledger)
	}
}

func TestCompiledInvalidSwitchPreventsMount(t *testing.T) {
	t.Parallel()
	values := validEnv()
	values["LLM_GATEWAY_FLEX_FIRST_LANES"] = "unknown-lane"
	cfg, err := readConfig(env(values))
	if err != nil {
		t.Fatal(err)
	}
	bench := docstoretest.Open(t)
	if _, err = mountGateway(cfg, bench.Store, &http.Client{}, clock.System{}, prometheus.NewRegistry()); err == nil {
		t.Fatal("mounted invalid policy")
	}
}

func TestCompiledFlexRetryWithinWindow(t *testing.T) {
	t.Parallel()
	rejected := providertest.Reply{Status: 429, Body: "{}", Header: map[string]string{"Retry-After": "1"}}
	g := compiledRig(t, nil, rejected, rejected)
	body := strings.Replace(structured, "chat-structured", "conv-structure", 1)
	got := g.do("POST", "/v1/chat/completions", body, "X-Omi-Background-Flex-Budget-Ms", "60000", "X-Omi-Request-Id", reqA)
	calls := g.provider.Calls()
	ledger := g.attempts(reqA)
	if got.status != 200 || len(calls) != 3 || len(ledger) != 3 || ledger[2]["retry_ordinal"] != int64(3) {
		t.Fatalf("retry %+v calls %+v ledger %+v", got, calls, ledger)
	}
	for i, c := range calls {
		if strings.Contains(c.Body, `"service_tier":"flex"`) != (i < 2) {
			t.Fatalf("wrong tier for call %d", i)
		}
	}
}

func TestCompiledProviderSchemaOrder(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil)
	const schema = `{"type":"object","properties":{"reasoning":{"type":"string"},"answer":{"type":"string"}}}`
	for i, body := range []string{
		strings.TrimSuffix(structured, "}") + `,"response_format":{"type":"json_schema","json_schema":{"name":"result","schema":` + schema + `}}}`,
		`{"model":"omi:auto:chat-agent","messages":[{"role":"user","content":"hi"}],"tools":[{"type":"function","function":{"name":"result","parameters":` + schema + `}}]}`,
	} {
		got := g.do("POST", "/v1/chat/completions", body)
		calls := g.provider.Calls()
		if got.status != 200 || len(calls) != i+1 || !strings.Contains(calls[i].Body, schema) {
			t.Fatalf("reply %+v calls %+v", got, calls)
		}
	}
}

func TestRefusalCorrelation(t *testing.T) {
	g := compiledRig(t, nil)
	for _, header := range []string{"Authorization", "X-Omi-Service-Caller"} {
		got := g.do("POST", "/v1/chat/completions", structured, header, "", "X-Omi-Request-Id", reqA)
		if got.status < 400 || got.header.Get("X-Omi-Request-Id") != reqA {
			t.Errorf("%s: %+v", header, got)
		}
	}
}

func TestCompiledStreamReceipt(t *testing.T) {
	const chunk = `{"id":"test","choices":[],"usage":{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18}}`
	g := compiledRig(t, nil, providertest.Reply{Status: 200, Body: "data: " + chunk + "\r\n\r\ndata: [DONE]\n\n"})
	body := strings.Replace(structured, "chat-structured", "conv-structure", 1)
	got := g.do("POST", "/v1/chat/completions", strings.TrimSuffix(body, "}")+`,"stream":true}`, "X-Omi-Request-Id", reqA)
	want := "data: " + strings.TrimSuffix(chunk, "}") + `,"_gateway_cache_receipt":{"lane":"omi:auto:conv-structure","mode":"none","prefix_tokens":0}}` + "\n\ndata: [DONE]\n\n"
	if got.status != 200 || got.header.Get("Content-Type") != "text/event-stream; charset=utf-8" || got.body != want {
		t.Fatalf("stream %+v", got)
	}
	calls := g.provider.Calls()
	if len(calls) != 1 || !strings.Contains(calls[0].Body, `"stream_options":{"include_usage":true}`) {
		t.Fatalf("calls %+v", calls)
	}
	if entries := g.attempts(reqA); len(entries) != 1 || entries[0]["total_tokens"] != int64(18) {
		t.Fatalf("ledger %+v", entries)
	}
}

func TestCompiledReadiness(t *testing.T) {
	t.Parallel()
	g := compiledRig(t, nil)
	if got := g.do("GET", "/ready", ""); got.status != 503 || !strings.Contains(got.body, "active provider is not configured") {
		t.Fatalf("ready: %+v", got)
	}
}
