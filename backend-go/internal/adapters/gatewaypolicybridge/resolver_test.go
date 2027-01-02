package gatewaypolicybridge

import (
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy"
	policy "github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestInvalidOrUnpinnedExportRefusesAllRequests(t *testing.T) {
	t.Parallel()
	// Appending whitespace keeps the policy valid but changes the reviewed digest.
	for _, document := range [][]byte{nil, []byte("{}"), append(gatewaypolicy.Compiled(), ' ')} {
		r, err := load(document, nil, clock.System{}, nil)
		if err == nil || r.Ready().MissingCredential == "" {
			t.Fatal("accepted invalid export")
		}
		if _, f := r.Chat(rules.Value{}, gateway.ChatOptions{}); f == nil || f.Class != rules.InvalidConfig {
			t.Fatalf("chat %+v", f)
		}
		if _, f := r.Embedding(rules.Value{}); f == nil || f.Class != rules.InvalidConfig {
			t.Fatalf("embedding %+v", f)
		}
	}
}

func compiledResolver(t *testing.T) gateway.Resolver {
	t.Helper()
	r, err := Load(nil, clock.Fixed{T: time.Date(2026, 12, 12, 0, 0, 0, 0, time.UTC)}, map[string]bool{"openai": true, "gemini": true, "openrouter": true, "perplexity": true, "anthropic": true})
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func resolve(t *testing.T, r gateway.Resolver, lane string, opts gateway.ChatOptions) gateway.ChatPlan {
	t.Helper()
	body, err := rules.ParseJSON([]byte(`{"model":"omi:auto:` + lane + `","messages":[{"role":"user","content":"hi"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	plan, f := r.Chat(body, opts)
	if f != nil {
		t.Fatal(f)
	}
	return plan
}

func TestRolloutAndFailureEligibility(t *testing.T) {
	t.Parallel()
	r := compiledResolver(t)
	state := r.Ready()
	if state.MissingCredential != "" || !slices.Contains(state.Lanes, "omi:auto:chat-structured") || state.RouteArtifactCount < len(state.Lanes) {
		t.Fatalf("ready %+v", state)
	}
	shadow := resolve(t, r, "chat-structured", gateway.ChatOptions{})
	if shadow.Serving.ArtifactID != "route.chat_structured.2026_06_20.001" || shadow.HasLKG || len(shadow.Serving.Steps) != 1 {
		t.Fatalf("shadow %+v", shadow)
	}
	desktop := resolve(t, r, "desktop-vertex-flash", gateway.ChatOptions{})
	steps := desktop.Serving.Steps
	if len(steps) != 2 || !slices.Contains(steps[0].TryNextOn, rules.Provider5xxOmiPaid) || slices.Contains(steps[0].TryNextOn, rules.BYOKAuth) {
		t.Fatalf("fallback %+v", steps)
	}
	capped := resolve(t, r, "desktop-vertex-flash", gateway.ChatOptions{AttemptCap: 1})
	if len(capped.Serving.Steps) != 1 || capped.Serving.MaxAttempts != 1 || capped.HasLKG || len(capped.Serving.Steps[0].TryNextOn) > 0 {
		t.Fatalf("cap %+v", capped)
	}
}

func TestFlexReserveCredentialsAndDeadline(t *testing.T) {
	t.Parallel()
	r := compiledResolver(t)
	for _, tc := range []struct {
		opts   gateway.ChatOptions
		window time.Duration
	}{
		{gateway.ChatOptions{BudgetMs: 60000}, 20 * time.Second},
		{gateway.ChatOptions{BudgetMs: 40000}, 0},
		{gateway.ChatOptions{BudgetMs: 60000, AttemptCap: 1}, 0},
		{gateway.ChatOptions{BudgetMs: 60000, Mode: gateway.BYOK}, 0},
	} {
		route := resolve(t, r, "conv-structure", tc.opts).Serving
		flex := route.Steps[0].Flex
		if route.Timeout != time.Duration(tc.opts.BudgetMs)*time.Millisecond || (flex == nil) != (tc.window == 0) || (flex != nil && flex.Window != tc.window) {
			t.Fatalf("options %+v route %+v", tc.opts, route)
		}
	}
}

func TestPriceUsesReportedTierAndPayer(t *testing.T) {
	t.Parallel()
	r := compiledResolver(t)
	ref := gateway.ProviderRef{Provider: "openai", Model: "gpt-6-luna"}
	receipt := rules.Receipt{HasUsage: true, Complete: true, Usage: rules.Usage{PromptTokens: 1000, UncachedInputTokens: 1000, TotalTokens: 1000}}
	if p := r.Price(ref, receipt, rules.UsageConfirmed, rules.PayerOmi); !p.HasCost || p.MicroUSD != 100 {
		t.Fatalf("standard %+v", p)
	}
	receipt.TrafficType = "flex"
	if p := r.Price(ref, receipt, rules.UsageConfirmed, rules.PayerOmi); !p.HasCost || p.MicroUSD != 50 {
		t.Fatalf("flex %+v", p)
	}
	if p := r.Price(ref, receipt, rules.UsageConfirmed, rules.PayerBYOK); p.Status != rules.CostNotOmi {
		t.Fatalf("byok %+v", p)
	}
	if p := r.Price(ref, rules.Receipt{}, rules.UsageIndeterminate, rules.PayerOmi); p.HasCost || p.Status != rules.CostIndeterminate {
		t.Fatalf("indeterminate %+v", p)
	}
	receipt.Complete = false
	if p := r.Price(ref, receipt, rules.UsageConfirmed, rules.PayerOmi); p.HasCost || p.Status != rules.CostIndeterminate {
		t.Fatalf("incomplete %+v", p)
	}
}

func TestLunaRequestUsesLaneDefaultsAndStripsUnsupportedParameters(t *testing.T) {
	t.Parallel()
	r := compiledResolver(t)
	body, err := rules.ParseJSON([]byte(`{"model":"omi:auto:chat-agent","messages":[{"role":"user","content":"hi"}],"temperature":0.4,"top_p":0.5,"stop":"end","google":{},"metadata":{"private":true}}`))
	if err != nil {
		t.Fatal(err)
	}
	plan, f := r.Chat(body, gateway.ChatOptions{})
	if f != nil {
		t.Fatal(f)
	}
	req := plan.Serving.Steps[0].Request
	for _, key := range []string{"google", "stop", "top_p", "temperature", "metadata"} {
		if _, ok := req.Get(key); ok {
			t.Errorf("forwarded %s", key)
		}
	}
	messages, ok := req.Get("messages")
	if !ok || len(messages.Arr) != 2 {
		t.Fatal("missing agent message")
	}
	if role, _ := messages.Arr[0].Get("role"); role.Str != "system" {
		t.Fatal("missing system prefix")
	}
}

func TestReadinessWiredProviders(t *testing.T) {
	t.Parallel()
	for _, keyed := range []bool{true, false} {
		r, err := Load(nil, clock.System{}, map[string]bool{"openai": keyed, "gemini": false})
		if err != nil {
			t.Fatal(err)
		}
		state := r.Ready()
		want := "llm gateway active provider is not configured"
		if !keyed {
			want = "llm gateway managed chat provider is not configured"
		}
		if state.MissingCredential != want || state.ChatProvider != "openai" || state.WebSearchProvider != "" || state.MessagesProvider != "" {
			t.Fatalf("keyed=%v: %+v", keyed, state)
		}
	}
	for _, stage := range []policy.RolloutStage{policy.StageActive, policy.StageShadow, policy.StageCanary, policy.StageDisabled} {
		if systemOneActive(policy.OpenRouterSystemOne, "openrouter", stage) != (stage == policy.StageActive) {
			t.Errorf("stage %s", stage)
		}
	}
}

func TestActiveWebSearchRequiresWiring(t *testing.T) {
	r, err := Load(nil, clock.System{}, map[string]bool{"openai": true, "gemini": true, "anthropic": true, "openrouter": true})
	if err != nil {
		t.Fatal(err)
	}
	if r.Ready().MissingCredential == "" {
		t.Fatal("active web search has no perplexity endpoint")
	}
}
