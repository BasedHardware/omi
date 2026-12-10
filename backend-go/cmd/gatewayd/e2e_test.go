package main

import (
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders/providertest"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

const (
	keyA = "0b0e7d5e-3b0a-4c58-9a3e-1f2f4d5e6a7b"
	reqA = "7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10"
)

func TestHealthIsOpenAndEveryOtherRouteNeedsServiceAuthentication(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	if got := g.do("GET", "/health", "", "Authorization", ""); got.status != 200 || got.body != `{"status":"healthy"}` {
		t.Fatalf("health: %+v", got)
	}
	cases := []struct {
		name    string
		headers []string
		status  int
		detail  string
	}{
		{"no token", []string{"Authorization", ""}, 401, "invalid service authentication"},
		{"a wrong token", []string{"Authorization", "Bearer wrong"}, 401, "invalid service authentication"},
		{"no caller", []string{"X-Omi-Service-Caller", ""}, 403, "missing service caller"},
		{"a caller off the allow-list", []string{"X-Omi-Service-Caller", "pusher"}, 403, "service caller is not allowed"},
		{"a uid that can not name a document", []string{"X-Omi-User-Uid", "uid-test/other"}, 403, "invalid service caller"},
	}
	for _, tc := range cases {
		for _, path := range []string{"/ready", "/v1/chat/completions/operations/" + keyA} {
			got := g.do("GET", path, "", tc.headers...)
			if got.status != tc.status || got.body != `{"detail":"`+tc.detail+`"}`+"\n" {
				t.Errorf("%s on %s: %+v", tc.name, path, got)
			}
		}
		if got := g.do("POST", "/v1/chat/completions", chatBody("hi"), tc.headers...); got.status != tc.status {
			t.Errorf("%s on chat: %+v", tc.name, got)
		}
	}
	if got := g.do("GET", "/ready", "", "Authorization", ""); got.header.Get("WWW-Authenticate") != "Bearer" {
		t.Errorf("a 401 must name the scheme: %v", got.header)
	}
	ready := g.do("GET", "/ready", "")
	if ready.status != 200 || !strings.HasPrefix(ready.body, `{"status":"ready","lanes":[`) || !strings.Contains(ready.body, `"managed_chat_provider":"openai"`) {
		t.Fatalf("ready: %+v", ready)
	}
	if len(g.provider.Calls()) != 0 {
		t.Fatalf("a refused request reached the provider: %v", g.provider.Calls())
	}
}

func TestAChatCompletionIsAnsweredUnderTheLaneNameAndRecordedOnce(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	got := g.do("POST", "/v1/chat/completions", chatBody("synthetic prompt"), "X-Omi-Request-Id", reqA, "X-Omi-LLM-Feature", "chat")
	want := strings.Replace(providertest.ChatCompletion, `"model":"provider-model"`, `"model":"`+testLane+`"`, 1)
	if got.status != 200 || got.body != want || got.header.Get("X-Omi-Request-Id") != reqA {
		t.Fatalf("chat: %+v", got)
	}
	calls := g.provider.Calls()
	if len(calls) != 1 || calls[0].Path != "/v1/chat/completions" || calls[0].Authorization != "Bearer test-provider-key" ||
		!strings.Contains(calls[0].Body, `"model":"provider-model"`) {
		t.Fatalf("provider calls: %+v", calls)
	}
	ledger := g.attempts(reqA)
	if len(ledger) != 1 {
		t.Fatalf("want one ledger record, got %d", len(ledger))
	}
	a := ledger[0]
	if a["user_uid"] != testUID || a["feature"] != "chat" || a["api_surface"] != "openai_chat_completions" || a["payer"] != "omi" ||
		a["outcome"] != "success" || a["provider"] != "openai" || a["configured_model"] != "provider-model" ||
		a["total_tokens"] != int64(18) || a["estimated_cost_micro_usd"] != int64(54) || a["lane_id"] != testLane {
		t.Fatalf("ledger record: %v", a)
	}
}

func TestARetriedProviderFailureRecordsEveryAttempt(t *testing.T) {
	t.Parallel()
	table := lanes()
	lane := table[testLane]
	lane.MaxAttempts = 2
	table[testLane] = lane
	g := start(t, table, providertest.Reply{Status: 500, Body: `{"error":"synthetic outage"}`})
	got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-Request-Id", reqA)
	if got.status != 200 || len(g.provider.Calls()) != 2 {
		t.Fatalf("chat after one retry: %+v, %d provider calls", got, len(g.provider.Calls()))
	}
	ledger := g.attempts(reqA)
	if len(ledger) != 2 || ledger[0]["outcome"] != "error" || ledger[0]["error_class"] != "provider_5xx_omi_paid" ||
		ledger[0]["usage_status"] != "indeterminate" || ledger[1]["outcome"] != "success" || ledger[1]["retry_ordinal"] != int64(2) {
		t.Fatalf("ledger: %v", ledger)
	}
}

func TestAFailedProviderIsAnsweredByTheNextOneAndBothAreRecorded(t *testing.T) {
	t.Parallel()
	table := lanes()
	lane := table[testLane]
	lane.Fallbacks = []gateway.ProviderRef{{Provider: "openai", Model: "provider-fallback"}}
	lane.TryNextOn = []rules.FailureClass{rules.Provider5xxOmiPaid}
	table[testLane] = lane
	g := start(t, table, providertest.Reply{Status: 503, Body: `{}`})
	got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-Request-Id", reqA)
	calls := g.provider.Calls()
	if got.status != 200 || len(calls) != 2 || !strings.Contains(calls[1].Body, `"model":"provider-fallback"`) {
		t.Fatalf("fallback: %+v %+v", got, calls)
	}
	ledger := g.attempts(reqA)
	if len(ledger) != 2 || ledger[1]["configured_model"] != "provider-fallback" || ledger[1]["fallback_reason"] != "provider_5xx_omi_paid" {
		t.Fatalf("ledger: %v", ledger)
	}
}

func TestAProviderRefusalReachesTheCallerAsAClassNeverAsProviderText(t *testing.T) {
	t.Parallel()
	g := start(t, lanes(), providertest.Reply{Status: 400, Body: `{"error":{"message":"PROVIDER-INTERNAL-TEXT","param":"messages"}}`})
	got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-Request-Id", reqA)
	if got.status != 400 || strings.Contains(got.body, "PROVIDER-INTERNAL-TEXT") ||
		!strings.Contains(got.body, `"message":"provider request failed: provider_invalid_request"`) ||
		!strings.Contains(got.body, `"code":"provider_request_rejected"`) {
		t.Fatalf("provider 400: %+v", got)
	}
	if ledger := g.attempts(reqA); len(ledger) != 1 || ledger[0]["outcome"] != "error" {
		t.Fatalf("a refused attempt is still recorded: %v", ledger)
	}
}

func TestRequestsTheGatewayRefusesNeverReachAProvider(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	cases := []struct {
		name, path, body string
		headers          []string
		status           int
		contains         string
	}{
		{"invalid JSON", "/v1/chat/completions", `{`, nil, 400, `"message":"request body must be valid JSON"`},
		{"a body that is not an object", "/v1/chat/completions", `[1]`, nil, 400, `"message":"request body must be an object"`},
		{"an unknown model", "/v1/chat/completions", `{"model":"omi:none"}`, nil, 404, `"code":"model_not_found"`},
		{"an idempotency key on the ordinary route", "/v1/chat/completions", chatBody("hi"), []string{"Idempotency-Key", keyA}, 400, `"code":"idempotency_operations_route_required"`},
		{"a streaming request, which is not ported", "/v1/chat/completions", `{"model":"` + testLane + `","stream":true}`, nil, 400, `"code":"capability_not_supported"`},
		{"a proactivity envelope, which is not ported", "/v1/chat/completions", chatBody("hi"), []string{"X-Omi-Proactivity-Item", "item-test"}, 400, `"code":"capability_not_supported"`},
		{"a keyed request with no key", "/v1/chat/completions/operations", chatBody("hi"), nil, 400, `{"error":{"code":"idempotency_invalid_key","message":"idempotency_invalid_key"}}`},
		{"a keyed streaming request", "/v1/chat/completions/operations", `{"stream":true}`, []string{"Idempotency-Key", keyA}, 400, `"code":"idempotency_nonstreaming_object_required"`},
		{"a keyed request with no owner", "/v1/chat/completions/operations", chatBody("hi"), []string{"Idempotency-Key", keyA, "X-Omi-User-Uid", ""}, 400, `"code":"idempotency_owner_required"`},
		{"a keyed proactivity request", "/v1/chat/completions/operations", chatBody("hi"), []string{"Idempotency-Key", keyA, "X-Omi-LLM-Feature", "proactivity_v2_x"}, 400, `"code":"idempotency_proactivity_unsupported"`},
		{"embeddings with no input", "/v1/embeddings", `{"model":"` + embedLane + `"}`, nil, 400, `"param":"input"`},
	}
	for _, tc := range cases {
		got := g.do("POST", tc.path, tc.body, tc.headers...)
		if got.status != tc.status || !strings.Contains(got.body, tc.contains) {
			t.Errorf("%s: %+v", tc.name, got)
		}
	}
	if len(g.provider.Calls()) != 0 || g.ledgerSize() != 0 {
		t.Fatalf("refused requests reached the provider %d times and wrote %d ledger records", len(g.provider.Calls()), g.ledgerSize())
	}
}

func TestEmbeddingsPassTheProviderBodyThroughAndRecordTheAttempt(t *testing.T) {
	t.Parallel()
	g := start(t, lanes(), providertest.Reply{Status: 200, Body: providertest.Embeddings})
	got := g.do("POST", "/v1/embeddings", `{"model":"`+embedLane+`","input":"synthetic text"}`, "X-Omi-Request-Id", reqA)
	if got.status != 200 || got.body != providertest.Embeddings {
		t.Fatalf("embeddings: %+v", got)
	}
	if calls := g.provider.Calls(); len(calls) != 1 || calls[0].Path != "/v1/embeddings" {
		t.Fatalf("provider calls: %+v", calls)
	}
	ledger := g.attempts(reqA)
	if len(ledger) != 1 || ledger[0]["api_surface"] != "openai_embeddings" || ledger[0]["feature"] != embedLane || ledger[0]["cache_mode"] != "none" {
		t.Fatalf("ledger: %v", ledger)
	}
}

func TestAForwardedKeyIsTheOnlyKeySpentAndItsCostIsNotOmis(t *testing.T) {
	t.Parallel()
	table := lanes()
	lane := table[testLane]
	lane.BYOK = true
	table[testLane] = lane
	g := start(t, table)
	got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-Request-Id", reqA, "X-Omi-Byok-Openai-Key", "byok-test-key")
	if calls := g.provider.Calls(); got.status != 200 || len(calls) != 1 || calls[0].Authorization != "Bearer byok-test-key" {
		t.Fatalf("byok: %+v %+v", got, calls)
	}
	ledger := g.attempts(reqA)
	if len(ledger) != 1 || ledger[0]["payer"] != "byok" || ledger[0]["cost_attribution_status"] != "excluded" || ledger[0]["estimated_cost_micro_usd"] != nil {
		t.Fatalf("ledger: %v", ledger)
	}
}

func TestAKeyedRequestIsDispatchedOnceAndReplayedByteForByte(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	first := g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA)
	if first.status != 200 || first.header.Get("X-Omi-Idempotency-Key") != keyA || first.header.Get("Cache-Control") != "no-store" {
		t.Fatalf("first: %+v", first)
	}
	second := g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA)
	looked := g.do("GET", "/v1/chat/completions/operations/"+keyA, "")
	for name, got := range map[string]reply{"replay": second, "lookup": looked} {
		if got.status != 200 || got.body != first.body || got.header.Get("X-Omi-Idempotency-Key") != keyA {
			t.Fatalf("%s: %+v", name, got)
		}
	}
	if conflict := g.do("POST", "/v1/chat/completions/operations", chatBody("another body"), "Idempotency-Key", keyA); conflict.status != 409 ||
		conflict.body != `{"error":{"code":"idempotency_conflict","message":"idempotency_conflict"}}` {
		t.Fatalf("conflict: %+v", conflict)
	}
	if other := g.do("GET", "/v1/chat/completions/operations/"+keyA, "", "X-Omi-User-Uid", "uid-test-2"); other.status != 404 {
		t.Fatalf("another user's lookup of the same key: %+v", other)
	}
	if calls := len(g.provider.Calls()); calls != 1 {
		t.Fatalf("the provider was called %d times for one key, want 1", calls)
	}
	ledger := g.attempts(keyA)
	if len(ledger) != 1 || ledger[0]["idempotency_environment"] != "local" || ledger[0]["idempotency_scope"] == nil {
		t.Fatalf("a committed result must have exactly one ledger record: %v", ledger)
	}
}

func TestConcurrentRequestsWithOneKeyDispatchOnce(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	const racers = 6
	results := make([]reply, racers)
	var wg sync.WaitGroup
	for i := range racers {
		wg.Go(func() {
			results[i] = g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA)
		})
	}
	wg.Wait()
	answered := 0
	for _, got := range results {
		switch {
		case got.status == 200:
			answered++
		case got.status == 409 && strings.Contains(got.body, "idempotency_pending") && got.header.Get("Retry-After") == "2":
		default:
			t.Fatalf("unexpected answer: %+v", got)
		}
	}
	if calls := len(g.provider.Calls()); calls != 1 || answered < 1 {
		t.Fatalf("%d provider calls and %d answers for one key, want exactly 1 call", calls, answered)
	}
	if n := g.ledgerSize(); n != 1 {
		t.Fatalf("%d ledger records for one dispatch", n)
	}
}

func TestAKeyedRequestWhoseOutcomeIsUnknownIsHeldAndNeverDispatchedAgain(t *testing.T) {
	t.Parallel()
	g := start(t, lanes(), providertest.Reply{Status: 500, Body: `{}`})
	first := g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA)
	if first.status != 502 || first.header.Get("X-Omi-Idempotency-Key") != "" || !strings.Contains(first.body, `"failure_class":"provider_5xx_omi_paid"`) {
		t.Fatalf("first: %+v", first)
	}
	for _, got := range []reply{
		g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA),
		g.do("GET", "/v1/chat/completions/operations/"+keyA, ""),
	} {
		if got.status != 409 || got.body != `{"error":{"code":"idempotency_indeterminate","message":"idempotency_indeterminate"}}` {
			t.Fatalf("a held key: %+v", got)
		}
	}
	if calls := len(g.provider.Calls()); calls != 1 {
		t.Fatalf("a held key was dispatched %d times", calls)
	}
	if ledger := g.attempts(keyA); len(ledger) != 1 || ledger[0]["outcome"] != "error" {
		t.Fatalf("the failed attempt of a held key is still recorded: %v", ledger)
	}
}

func TestNothingIsRecordedOrClaimedForAnAccountBeingDeleted(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	g.bench.Mark(t, testUID, map[string]any{"wipe_status": "pending"})
	keyed := g.do("POST", "/v1/chat/completions/operations", chatBody("hi"), "Idempotency-Key", keyA)
	if keyed.status != 403 || keyed.body != `{"error":{"code":"idempotency_owner_unavailable","message":"idempotency_owner_unavailable"}}` {
		t.Fatalf("keyed: %+v", keyed)
	}
	if calls := len(g.provider.Calls()); calls != 0 {
		t.Fatalf("a keyed request for an account being deleted reached the provider %d times", calls)
	}
	// The ordinary route has no claim to refuse on; Python and this draft both answer it.
	// What neither may do is write the account's ledger record.
	if got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-Request-Id", reqA); got.status != 200 {
		t.Fatalf("unkeyed: %+v", got)
	}
	if n := g.ledgerSize(); n != 0 {
		t.Fatalf("%d ledger records were written for an account being deleted", n)
	}
	if g.bench.Exists(t, "users/"+testUID+"/llm_gateway_idempotency_claims/"+keyA) {
		t.Fatal("a claim was written for an account being deleted")
	}
}

func TestAnUnattributedRequestIsServedAndItsLedgerGapIsCounted(t *testing.T) {
	t.Parallel()
	g := start(t, lanes())
	if got := g.do("POST", "/v1/chat/completions", chatBody("hi"), "X-Omi-User-Uid", ""); got.status != 200 {
		t.Fatalf("unattributed chat: %+v", got)
	}
	// Python writes this attempt with a null uid. The fenced store has no unowned write yet
	// (docs/ports/gateway/requests/docstore-create-unowned.md), so this draft counts it.
	if n := g.ledgerSize(); n != 0 {
		t.Fatalf("an unowned attempt was written: %d", n)
	}
}
