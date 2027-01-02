package gatewaypolicybridge

import (
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy"
	policy "github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Pin the reviewed export independently of the embedded bytes.
const compiledDigest = "sha256:ede3f08ec91c7127a4b907b3456ea4b4c5d3c11b59da01a8fb348ff81b37b7bb"

type resolver struct {
	snapshot    *gatewaypolicy.Snapshot
	clk         clock.Clock
	credentials map[string]bool
}

// Load validates the embedded policy and startup switches. Credentials maps
// each wired provider to whether it has a managed key.
func Load(lookup gatewaypolicy.Lookup, clk clock.Clock, credentials map[string]bool) (gateway.Resolver, error) {
	return load(gatewaypolicy.Compiled(), lookup, clk, credentials)
}

func load(document []byte, lookup gatewaypolicy.Lookup, clk clock.Clock, credentials map[string]bool) (gateway.Resolver, error) {
	if lookup == nil {
		lookup = func(string) (string, bool) { return "", false }
	}
	s, err := gatewaypolicy.Load(document, lookup)
	if err != nil || s.Digest() != compiledDigest || clk == nil {
		return Unavailable{}, errors.New("gateway policy validation or digest check failed")
	}
	return resolver{s, clk, maps.Clone(credentials)}, nil
}

func (r resolver) Ready() gateway.Readiness {
	c := r.snapshot.Config()
	state := gateway.Readiness{Lanes: slices.Sorted(maps.Keys(c.Lanes)), RouteArtifactCount: len(c.Routes)}
	if len(state.Lanes) == 0 {
		state.MissingCredential = unavailableDetail
	}
	for _, id := range state.Lanes {
		lane := c.Lanes[id]
		route, ok := c.Routes[lane.ActiveRoute]
		if !ok || route.LaneID != id || route.Surface != lane.Surface || route.Primary.Model == "" || route.Primary.Provider == "" {
			state.MissingCredential = unavailableDetail
			return state
		}
		provider := route.Primary.Provider
		keyed, wired := r.credentials[provider]
		if !wired {
			if route.Rollout.Stage == policy.StageActive {
				state.MissingCredential = "llm gateway active provider is not configured"
			}
			continue
		}
		if route.Credential.Mode == policy.BYOK {
			continue
		}
		switch {
		case lane.Surface == policy.AnthropicMessages && provider == "anthropic":
			state.MessagesProvider = provider
		case lane.Surface == policy.OpenAIChatCompletions && provider == "openai":
			state.ChatProvider = provider
		case lane.Surface == policy.OpenAIChatCompletions && provider == "perplexity":
			state.WebSearchProvider = provider
		case systemOneActive(lane.Surface, provider, route.Rollout.Stage):
			if !keyed {
				state.MissingCredential = "llm gateway managed systemone provider is not configured"
			}
		}
	}
	return r.checkManagedKeys(state)
}

func (r resolver) checkManagedKeys(state gateway.Readiness) gateway.Readiness {
	for _, check := range []struct{ provider, label string }{
		{state.MessagesProvider, "messages"}, {state.ChatProvider, "chat"}, {state.WebSearchProvider, "web search"},
	} {
		if check.provider != "" && !r.credentials[check.provider] {
			state.MissingCredential = "llm gateway managed " + check.label + " provider is not configured"
			break
		}
	}
	return state
}

func failure(e *policy.Rejection) *rules.Failure {
	return &rules.Failure{Code: rules.ErrorCode(e.Code), Class: rules.FailureClass(e.FailureClass), Message: e.Message, Param: e.Param, HasParam: e.Param != ""}
}

func decode(v rules.Value) (map[string]any, *rules.Failure) {
	raw, err := rules.Encode(v, rules.Format{})
	if err == nil {
		if body, decodeErr := gatewaypolicy.DecodeBody(raw); decodeErr == nil {
			return body, nil
		}
	}
	f := rules.InvalidRequest("invalid request body", "")
	return nil, &f
}

func stepFor(ref policy.ProviderRef, request map[string]any) (gateway.Step, *rules.Failure) {
	raw, err := json.Marshal(request)
	if err != nil {
		return gateway.Step{}, refused()
	}
	v, err := rules.ParseJSON(raw)
	if err != nil {
		return gateway.Step{}, refused()
	}
	return gateway.Step{Ref: gateway.ProviderRef(ref), Request: v}, nil
}

func routeFor(lane policy.Lane, route policy.Route, limit int) gateway.PlanRoute {
	mode := gateway.OmiPaid
	if route.Credential.Mode == policy.BYOK {
		mode = gateway.BYOK
	}
	return gateway.PlanRoute{ArtifactID: route.ID, MaxAttempts: policy.MaxAttempts(lane, route, limit, 0),
		Timeout: time.Duration(route.RequestMs) * time.Millisecond, PaidBy: mode, AllowsBYOKToOmiFallback: route.Credential.AllowBYOKToOmiPaidFallback}
}

func (r resolver) Embedding(v rules.Value) (gateway.EmbeddingPlan, *rules.Failure) {
	body, f := decode(v)
	if f != nil {
		return gateway.EmbeddingPlan{}, f
	}
	resolved, req, e := r.snapshot.ResolveEmbedding(body)
	if e != nil {
		return gateway.EmbeddingPlan{}, failure(e)
	}
	ref := resolved.Route.Primary
	request := map[string]any{"model": ref.Model, "input": req.Inputs}
	if ref.Provider == "gemini" {
		if req.TaskType != "" {
			request["task_type"] = req.TaskType
		}
		if req.Title != "" {
			request["title"] = req.Title
		}
	}
	step, f := stepFor(ref, request)
	if f != nil {
		return gateway.EmbeddingPlan{}, f
	}
	route := routeFor(resolved.Lane, resolved.Route, 0)
	route.Steps = []gateway.Step{step}
	return gateway.EmbeddingPlan{LaneID: resolved.Lane.ID, Route: route}, nil
}

func (r resolver) Price(ref gateway.ProviderRef, receipt rules.Receipt, status rules.UsageStatus, payer rules.Payer) rules.Priced {
	u := receipt.Usage
	// A stream marks its status confirmed on any reported usage; incomplete counts must
	// not be priced, or missing ones would cost $0.
	if receipt.HasUsage && !receipt.Complete && status == rules.UsageConfirmed {
		status = rules.UsageIndeterminate
	}
	estimate := r.snapshot.EstimateCost(policy.CostInput{
		Provider: ref.Provider, Model: ref.Model, Payer: string(payer), TrafficType: receipt.TrafficType, At: r.clk.Now(),
		HasUsage: receipt.HasUsage, UsageStatus: policy.UsageStatus(status), Usage: policy.Usage{
			Unit: policy.UnitTokens, PromptTokens: u.PromptTokens, CachedInputTokens: u.CachedInputTokens, UncachedInputTokens: u.UncachedInputTokens,
			OutputTokens: u.OutputTokens, ReasoningTokens: u.ReasoningTokens, OutputIncludesReasoning: u.OutputIncludesReasoning,
			ToolUsePromptTokens: u.ToolUsePromptTokens, CacheWriteTokens: u.CacheWriteTokens, CacheWriteTTL: u.CacheWriteTTL,
			TotalTokens: u.TotalTokens, CacheStatus: policy.CacheStatus(u.CacheStatus),
		}})
	return rules.Priced{Status: rules.CostStatus(estimate.Status), MicroUSD: estimate.CostMicroUSD, HasCost: estimate.HasCost,
		SavingsMicroUSD: estimate.CacheSavingsMicroUSD, HasSavings: estimate.HasSavings, RateCardID: estimate.RateCardID, Basis: estimate.Basis}
}

func systemOneActive(surface policy.Surface, provider string, stage policy.RolloutStage) bool {
	return surface == policy.OpenRouterSystemOne && provider == "openrouter" && stage == policy.StageActive
}
