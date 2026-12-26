package gatewaypolicybridge

import (
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	policy "github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func (r resolver) Chat(v rules.Value, opts gateway.ChatOptions) (gateway.ChatPlan, *rules.Failure) {
	body, f := decode(v)
	if f != nil {
		return gateway.ChatPlan{}, f
	}
	resolved, e := r.snapshot.ResolveChat(body)
	if e != nil {
		return gateway.ChatPlan{}, failure(e)
	}
	serving, e := r.snapshot.Serve(resolved)
	if e != nil {
		return gateway.ChatPlan{}, failure(e)
	}
	stream := resolved.Request.Forwarded["stream"] == true
	plan := gateway.ChatPlan{LaneID: resolved.Lane.ID, Model: resolved.Request.Model, Stream: stream}
	limit := policy.AttemptCap(resolved.Lane, false, false, opts.AttemptCap)
	plan.Serving, f = r.chatRoute(v, resolved, serving.Route, opts, limit, true)
	if f != nil {
		return gateway.ChatPlan{}, f
	}
	for _, class := range policy.FailureClasses() {
		a := policy.Attempt{Phase: policy.BeforeOutput, Class: class, Last: true, Capped: limit > 0, Streaming: stream, OnLKG: serving.IsLKG}
		if r.snapshot.NextStep(resolved, serving.Route, a) == policy.StepLKG {
			plan.LKGOn = append(plan.LKGOn, rules.FailureClass(class))
		}
	}
	if len(plan.LKGOn) > 0 {
		plan.HasLKG = true
		plan.LastKnownGood, f = r.chatRoute(v, resolved, resolved.LastKnownGood, opts, 0, false)
		if f != nil {
			return gateway.ChatPlan{}, f
		}
	}
	return plan, nil
}

func (r resolver) chatRoute(original rules.Value, res policy.Resolved, route policy.Route, opts gateway.ChatOptions, limit int, first bool) (gateway.PlanRoute, *rules.Failure) {
	mode := policy.OmiPaid
	if opts.Mode == gateway.BYOK {
		mode = policy.BYOK
	}
	budgetMs := opts.BudgetMs
	if res.Lane.ID == "omi:auto:conversation-v3-summary" {
		budgetMs = opts.SummaryBudgetMs
	}
	budget := r.snapshot.PlanBudget(res, route, mode, limit > 0, budgetMs)
	plan := routeFor(res.Lane, route, limit)
	plan.Timeout = time.Duration(budget.BudgetMs) * time.Millisecond
	for i, ref := range route.Refs() {
		request := providerRequest(res.Request, route, ref)
		cached := r.snapshot.PlanCache(res.Lane, ref, request)
		sanitize(cached.Request, ref, r.snapshot.Config().PT)
		step, f := chatStep(ref, cached.Request, original)
		if f != nil {
			return gateway.PlanRoute{}, f
		}
		step.CacheablePrefixTokens = cached.Decision.PrefixTokens
		if first && i == 0 {
			facts := policy.FlexFacts{Lane: res.Lane, Provider: ref, Primary: route.Primary, Mode: mode, Capped: limit > 0, Forwarded: res.Request.Forwarded}
			step.Flex = r.flex(facts, budget)
		}
		if i < len(route.Fallbacks) {
			for _, class := range policy.FailureClasses() {
				a := policy.Attempt{Phase: policy.BeforeOutput, Class: class, Failed: ref, Capped: limit > 0, OnLKG: !first}
				if r.snapshot.NextStep(res, route, a) == policy.StepNextProvider {
					step.TryNextOn = append(step.TryNextOn, rules.FailureClass(class))
				}
			}
		}
		plan.Steps = append(plan.Steps, step)
		if limit > 0 {
			break
		}
	}
	return plan, nil
}

// Policy forwards response formats and tools unchanged. Keep their ordered
// trees out of map serialization, including schemas nested in tool parameters.
func chatStep(ref policy.ProviderRef, request map[string]any, original rules.Value) (gateway.Step, *rules.Failure) {
	var ordered []rules.Member
	for _, key := range []string{"response_format", "tools"} {
		if _, forwarded := request[key]; !forwarded {
			continue
		}
		if value, ok := original.Get(key); ok {
			ordered = append(ordered, rules.Member{Key: key, Val: value})
			delete(request, key)
		}
	}
	step, f := stepFor(ref, request)
	if f != nil {
		return gateway.Step{}, f
	}
	step.Request.Obj = append(step.Request.Obj, ordered...)
	return step, nil
}

func providerRequest(req policy.ChatRequest, route policy.Route, ref policy.ProviderRef) map[string]any {
	request := map[string]any{"model": ref.Model, "messages": req.Messages, "stream": false}
	if extra, ok := route.ProviderOptions["extra_body"].(map[string]any); ok {
		maps.Copy(request, extra)
	}
	maps.Copy(request, route.ProviderOptions)
	delete(request, "extra_body")
	if route.LaneID == "omi:auto:chat-agent" {
		request["messages"] = agentMessages(req.Messages)
	}
	if req.ResponseFormat != nil {
		request["response_format"] = req.ResponseFormat
	}
	maps.Copy(request, req.Forwarded)
	request, _ = policy.ApplyOutputBudget(request, route.OutputBudget)
	return request
}

func (r resolver) flex(facts policy.FlexFacts, b policy.RequestBudget) *gateway.FlexPlan {
	window := time.Duration(b.FlexWindowMs) * time.Millisecond
	scoped := window > 0
	if scoped {
		if !policy.FlexWindowAllows(window) {
			return nil
		}
	} else {
		sw := r.snapshot.Switches()
		if !b.LegacyFlexAllowed || !policy.FlexFirstApplies(sw, facts) {
			return nil
		}
		window = time.Duration(policy.FlexFirstTimeoutMs(sw, facts.Lane, b.BudgetMs)) * time.Millisecond
	}
	return &gateway.FlexPlan{Window: window, After: func(f rules.ProviderFault, attempt int, left time.Duration, jitter float64) gateway.FlexDecision {
		step, wait := policy.AfterFlexFailure(policy.FlexFailure{
			Class: policy.FailureClass(f.Class), UpstreamStatus: f.UpstreamStatus, UsageReported: f.UsageReported, Scoped: scoped,
			FlexAttempts: attempt, RetryAfter: time.Duration(min(f.RetryAfterSeconds, float64(policy.BackgroundFlexMaxBudgetMs)/1000) * float64(time.Second)), WindowLeft: left, Jitter: time.Duration(jitter * float64(policy.BackoffJitterMax)),
		})
		return gateway.FlexDecision{Standard: step == policy.FlexStandard, Retry: step == policy.FlexRetry, Wait: wait}
	}, Allows: func(left time.Duration) bool {
		if scoped {
			return policy.FlexWindowAllows(left)
		}
		return left >= time.Millisecond
	}}
}
