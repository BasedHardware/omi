package rules

import (
	"encoding/json"
	"maps"
	"os"
	"slices"
	"testing"
	"time"
)

func ledgerInvocation() Invocation {
	return Invocation{
		ID: "11111111-1111-4111-8111-111111111111", RequestID: "22222222-2222-4222-8222-222222222222",
		Caller:  Caller{Name: "backend", UserUID: "uid-test-1", AppPlatform: "mobile"},
		Feature: "conv_structure", APISurface: "openai_chat_completions", Payer: PayerOmi,
		OccurredAt: time.Date(2026, 12, 10, 23, 59, 59, 123456000, time.UTC),
	}
}

func ledgerPlans() Plans {
	return Plans{Known: []string{"basic", "unlimited", "architect"}, Aliases: map[string]string{"pro": "architect"}}
}

func TestEventCarriesThePythonLedgerFields(t *testing.T) {
	t.Parallel()
	receipt := Receipt{HasUsage: true, Complete: true, ResponseID: "chatcmpl_fake", ModelVersion: "gpt-synthetic", Usage: Usage{
		PromptTokens: 10, UncachedInputTokens: 10, OutputTokens: 5, TotalTokens: 15, OutputIncludesReasoning: true,
		CacheStatus: CacheNotReported,
	}}
	attempt := NewAttempt(Attempt{
		Ordinal: 1, Provider: "openai", ConfiguredModel: "gpt-synthetic", RouteArtifactID: "route-1", RetryOrdinal: 1,
		Outcome: OutcomeSuccess, ErrorClass: "none", Receipt: receipt, LaneID: "omi:auto:conv-structure", CacheMode: "implicit",
	}, "")
	priced := Priced{Status: CostEstimated, MicroUSD: 42, HasCost: true, SavingsMicroUSD: 0, HasSavings: true, RateCardID: "card-1", Basis: "marginal_token_rates_excludes_cache_storage"}
	sub := Subscription{UserExists: true, HasPlan: true, Plan: " pro "}
	doc := Event(ledgerInvocation(), attempt, priced, sub, ledgerPlans())
	want := map[string]any{
		"attempt_id": "11111111-1111-4111-8111-111111111111:1", "occurred_at": "2026-12-10T23:59:59.123456+00:00",
		"date": "2026-12-10", "user_uid": "uid-test-1", "usage_status": "confirmed", "cost_status": "estimated",
		"estimated_cost_micro_usd": int64(42), "subscription_tier": "pro", "plan_id": "architect",
		"plan_attribution_status": "complete", "cost_attribution_status": "complete", "cache_mode": "implicit",
		"lane_id": "omi:auto:conv-structure", "product_lane": nil, "tenant_marker": nil, "payer": "omi",
		"cache_field_reported": false, "unit_type": "tokens", "retry_ordinal": int64(1),
	}
	for field, value := range want {
		if field == "tenant_marker" {
			continue
		}
		if doc[field] != value {
			t.Errorf("%s = %#v, want %#v", field, doc[field], value)
		}
	}
	if _, has := doc["idempotency_scope"]; has {
		t.Error("an unkeyed attempt must not carry an idempotency scope")
	}
	if _, has := doc["cost_exclusion"]; has {
		t.Error("an Omi-paid priced attempt has no exclusion")
	}
}

func TestEventFieldNamesAndDefaultsEqualPythons(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var vectors struct {
		EventFields struct {
			Unkeyed  []string       `json:"unkeyed"`
			Keyed    []string       `json:"keyed"`
			Defaults map[string]any `json:"no_usage_defaults"`
		} `json:"event_fields"`
	}
	if err := json.Unmarshal(raw, &vectors); err != nil || len(vectors.EventFields.Unkeyed) == 0 {
		t.Fatalf("decode event fields: %v", err)
	}
	inv := ledgerInvocation()
	inv.Caller.AppPlatform = ""
	attempt := NewAttempt(Attempt{
		Ordinal: 1, Provider: "openai", ConfiguredModel: "gpt-synthetic", RouteArtifactID: "route-1", RetryOrdinal: 1,
		Outcome: OutcomeSuccess, ErrorClass: "none",
	}, "")
	priced := Priced{Status: CostUnpriced, Basis: "provider_did_not_report_usage"}
	unkeyed := Event(inv, attempt, priced, Subscription{}, ledgerPlans())
	if got := slices.Sorted(maps.Keys(unkeyed)); !slices.Equal(got, vectors.EventFields.Unkeyed) {
		t.Errorf("unkeyed fields differ from Python:\n go     %v\n python %v", got, vectors.EventFields.Unkeyed)
	}
	inv.Scope, inv.Environment = "s", "prod"
	if got := slices.Sorted(maps.Keys(Event(inv, attempt, priced, Subscription{}, ledgerPlans()))); !slices.Equal(got, vectors.EventFields.Keyed) {
		t.Errorf("keyed fields differ from Python:\n go     %v\n python %v", got, vectors.EventFields.Keyed)
	}
	for field, want := range vectors.EventFields.Defaults {
		got := unkeyed[field]
		if n, isInt := got.(int64); isInt {
			got = float64(n)
		}
		if got != want {
			t.Errorf("%s = %#v, Python %#v", field, got, want)
		}
	}
}

func TestEventAttribution(t *testing.T) {
	t.Parallel()
	failed := NewAttempt(Attempt{Ordinal: 2, Provider: "openai", ConfiguredModel: "m", RetryOrdinal: 2, Outcome: OutcomeError, ErrorClass: "provider_5xx_omi_paid"}, UsageIndeterminate)
	cases := []struct {
		name      string
		inv       func(*Invocation)
		priced    Priced
		sub       Subscription
		tier      string
		plan      any
		planState string
		cost      string
		exclusion any
	}{
		{"a failed attempt is indeterminate and its cost is missing, never zero", func(*Invocation) {},
			Priced{Status: CostIndeterminate, Basis: "usage_indeterminate"}, Subscription{UserExists: true, HasPlan: true, Plan: "unlimited"},
			"unlimited", "unlimited", "complete", "missing", nil},
		{"a BYOK attempt is excluded from Omi cost", func(inv *Invocation) { inv.Payer = PayerBYOK },
			Priced{Status: CostNotOmi, HasCost: true, HasSavings: true, Basis: "byok_not_omi_cogs"}, Subscription{UserExists: true},
			"basic", nil, "missing", "excluded", "byok_provider_cost"},
		{"an owner with no user document is basic tier with a missing plan, not assumed free", func(*Invocation) {},
			Priced{Status: CostUnpriced, Basis: "rate_card_missing"}, Subscription{},
			"basic", nil, "missing", "missing", nil},
		{"the legacy free plan is the basic plan", func(*Invocation) {},
			Priced{Status: CostEstimated, HasCost: true, MicroUSD: 1}, Subscription{UserExists: true, HasPlan: true, Plan: "free"},
			"basic", "basic", "complete", "complete", nil},
		{"an unknown plan keeps its tier text and has no catalog plan", func(*Invocation) {},
			Priced{Status: CostEstimated, HasCost: true, MicroUSD: 1}, Subscription{UserExists: true, HasPlan: true, Plan: "mystery"},
			"mystery", nil, "missing", "complete", nil},
		{"an attempt with no owner is unattributed", func(inv *Invocation) { inv.Caller.UserUID = "" },
			Priced{Status: CostEstimated, HasCost: true, MicroUSD: 1}, Subscription{},
			"unattributed", nil, "missing", "complete", nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			inv := ledgerInvocation()
			tc.inv(&inv)
			doc := Event(inv, failed, tc.priced, tc.sub, ledgerPlans())
			if doc["subscription_tier"] != tc.tier || doc["plan_id"] != tc.plan || doc["plan_attribution_status"] != tc.planState ||
				doc["cost_attribution_status"] != tc.cost || doc["cost_exclusion"] != tc.exclusion {
				t.Fatalf("tier=%v plan=%v plan_status=%v cost=%v exclusion=%v", doc["subscription_tier"], doc["plan_id"],
					doc["plan_attribution_status"], doc["cost_attribution_status"], doc["cost_exclusion"])
			}
		})
	}
	whole := ledgerInvocation()
	whole.OccurredAt = time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	if got := Event(whole, failed, Priced{}, Subscription{}, ledgerPlans())["occurred_at"]; got != "2026-01-02T03:04:05+00:00" {
		t.Fatalf("a whole second has no fraction, as datetime.isoformat writes it: %v", got)
	}
}

func TestRollup(t *testing.T) {
	t.Parallel()
	inv := ledgerInvocation()
	sub := Subscription{UserExists: true, HasPlan: true, Plan: "unlimited"}
	ok := NewAttempt(Attempt{Ordinal: 1, Provider: "OpenAI ", Outcome: OutcomeSuccess, ErrorClass: "none"}, "")
	priced := Priced{Status: CostEstimated, MicroUSD: 40, HasCost: true}
	rollup, has := RollupFor(inv, ok, priced, sub, ledgerPlans(), "abcdef0123456789")
	if !has || rollup.Key != "2026-12-10_abcdef0123456789" {
		t.Fatalf("rollup key %q has=%v", rollup.Key, has)
	}
	if rollup.Increments["attempts"] != 1 || rollup.Increments["cost_micro_usd_sum"] != 40 ||
		rollup.Increments["cost_openai"] != 40 || rollup.Increments["fc_extraction"] != 40 || len(rollup.Increments) != 4 {
		t.Fatalf("a priced attempt adds its cost to the total, the provider and the feature class: %v", rollup.Increments)
	}
	failed := NewAttempt(Attempt{Ordinal: 2, Provider: "anthropic", Outcome: OutcomeError, ErrorClass: "x"}, UsageIndeterminate)
	next, _ := RollupFor(inv, failed, Priced{Status: CostIndeterminate}, sub, ledgerPlans(), "abcdef0123456789")
	if next.Increments["attempts_unpriced"] != 1 || len(next.Increments) != 2 {
		t.Fatalf("an unpriced attempt counts itself and nothing else: %v", next.Increments)
	}
	merged := MergeRollups(rollup, next)
	if merged.Increments["attempts"] != 2 || merged.Increments["attempts_unpriced"] != 1 || merged.Increments["cost_micro_usd_sum"] != 40 {
		t.Fatalf("two attempts of one request merge into one document change: %v", merged.Increments)
	}
	anonymous := inv
	anonymous.Caller.UserUID = ""
	if _, has := RollupFor(anonymous, ok, priced, Subscription{}, ledgerPlans(), ""); has {
		t.Fatal("an attempt with no owner has no per-user-day rollup")
	}
	classes := map[string]string{
		"": "extraction", "desktop_chat": "desktop", "proactive_notification": "proactive_notification", "chat_agent": "chat",
		"persona_x": "chat", "translation": "translation", "memory_embedding": "embeddings", "conv_structure": "extraction",
	}
	for feature, want := range classes {
		if got := FeatureClass(feature); got != want {
			t.Errorf("FeatureClass(%q) = %q, want %q", feature, got, want)
		}
	}
}

func TestNewAttemptUsageStatus(t *testing.T) {
	t.Parallel()
	parsed := func(body string) Value {
		value, err := ParseJSON([]byte(body))
		if err != nil {
			t.Fatal(err)
		}
		return value
	}
	complete := Receipt{HasUsage: true, Complete: true}
	cases := []struct {
		name     string
		receipt  Receipt
		explicit UsageStatus
		want     UsageStatus
	}{
		{"complete usage is confirmed", complete, "", UsageConfirmed},
		{"absent usage is not reported", Receipt{}, "", UsageNotReported},
		{"a failed attempt is indeterminate whatever it reported", complete, UsageIndeterminate, UsageIndeterminate},
		{"incomplete usage is indeterminate", Receipt{HasUsage: true}, "", UsageIndeterminate},
		{"an embedding without usage", EmbeddingReceipt(parsed(`{}`)), "", UsageIndeterminate},
		{"an embedding with usage", EmbeddingReceipt(parsed(`{"usage":{"prompt_tokens":3,"total_tokens":3}}`)), "", UsageConfirmed},
		{"a chat with partial usage", ChatReceipt(parsed(`{"usage":{"prompt_tokens":3}}`), false), "", UsageIndeterminate},
	}
	for _, tc := range cases {
		if got := NewAttempt(Attempt{Receipt: tc.receipt}, tc.explicit).Status; got != tc.want {
			t.Errorf("%s: %s, want %s", tc.name, got, tc.want)
		}
	}
}

func TestStreamTerminalAndShapes(t *testing.T) {
	t.Parallel()
	terminals := []struct {
		name     string
		end      StreamEnd
		sawUsage bool
		outcome  Outcome
		class    string
		status   UsageStatus
	}{
		{"a stream that reached its marker with usage is a confirmed success", EndDone, true, OutcomeSuccess, "none", UsageConfirmed},
		{"a stream that reached its marker without usage did not report", EndDone, false, OutcomeSuccess, "none", UsageNotReported},
		{"a stream that ended without its marker is indeterminate", EndEOF, true, OutcomeError, "eof_before_terminal_marker", UsageIndeterminate},
		{"a provider fault after output is indeterminate and named midstream", EndProviderFault, true, OutcomeError, "provider_5xx_omi_paid_midstream", UsageIndeterminate},
		{"a client that left is recorded as cancelled with indeterminate usage", EndClientGone, false, OutcomeCancelled, "client_cancelled", UsageIndeterminate},
		{"an empty stream is an error before output", EndEmpty, false, OutcomeError, "empty_stream_before_output", UsageIndeterminate},
		{"an oversized frame is an invalid frame", EndBadFrame, false, OutcomeError, "invalid_sse_frame", UsageIndeterminate},
	}
	for _, tc := range terminals {
		outcome, class, status := StreamTerminal(tc.end, tc.sawUsage, Provider5xxOmiPaid)
		if outcome != tc.outcome || class != tc.class || status != tc.status {
			t.Errorf("%s: got %s %s %s", tc.name, outcome, class, status)
		}
	}
	good := mustParse(t, `{"object":"chat.completion","id":"x","model":"m","choices":[{"message":{"role":"assistant"}}]}`)
	if !ChatShapeOK(good) {
		t.Error("a chat completion with an assistant message is accepted")
	}
	for _, bad := range []string{
		`{"object":"other","id":"x","model":"m","choices":[{"message":{"role":"assistant"}}]}`,
		`{"object":"chat.completion","id":"","model":"m","choices":[{"message":{"role":"assistant"}}]}`,
		`{"object":"chat.completion","id":"x","model":"m","choices":[]}`,
		`{"object":"chat.completion","id":"x","model":"m","choices":[{"message":{"role":"user"}}]}`,
	} {
		if ChatShapeOK(mustParse(t, bad)) {
			t.Errorf("accepted %s", bad)
		}
	}
	if !EmbeddingsShapeOK(mustParse(t, `{"object":"list","data":[{"embedding":[0.1]}]}`)) ||
		EmbeddingsShapeOK(mustParse(t, `{"object":"list","data":[]}`)) ||
		EmbeddingsShapeOK(mustParse(t, `{"object":"list","data":[{"embedding":"x"}]}`)) {
		t.Error("an embeddings list needs a non-empty data array of embedding arrays")
	}
	if inputs, message, _ := EmbeddingInputs(mustParse(t, `"one"`)); len(inputs) != 1 || message != "" {
		t.Error("a single string is one input")
	}
	if _, _, param := EmbeddingInputs(mustParse(t, `["a",""]`)); param != "input[1]" {
		t.Errorf("an empty item names its index: %q", param)
	}
	if _, message, _ := EmbeddingInputs(mustParse(t, `[]`)); message != "input must contain between 1 and 2048 items" {
		t.Errorf("an empty list: %q", message)
	}
	var decoder SSEDecoder
	if _, err := decoder.Feed(make([]byte, MaxSSEFrameBytes+1)); err == nil {
		t.Error("a frame over the bound must fail the decoder")
	}
}
