package gateway

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// trace collects the provider attempts of one request, in order.
type trace struct {
	attempts []rules.Attempt
	terminal bool
}

func (t *trace) add(a rules.Attempt, explicit rules.UsageStatus) {
	a.Ordinal = len(t.attempts) + 1
	t.attempts = append(t.attempts, rules.NewAttempt(a, explicit))
}

// send is one provider call; read checks a 200 body and takes its usage receipt.
type (
	send func(ctx context.Context, call apix.Call, step Step, cred Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault)
	read func(step Step, response rules.Value) (receipt rules.Receipt, cacheMode string, ok bool)
)

// job is the execution state of one request.
type job struct {
	lane     string
	cred     Credentials
	deadline time.Time
	// budget bounds provider calls across the whole request; zero is no bound. A keyed
	// request has a budget of one: its claim covers one paid dispatch.
	budget  int
	prepare func(rules.Value) rules.Value
	send    send
	read    read
	trace   *trace
	stream  *chatStream
}

// runRoute tries the route's providers in order. A later provider is tried only after a
// failure the earlier step allows to move on, and never under a budget.
func (u *unit) runRoute(ctx context.Context, call apix.Call, j job, route PlanRoute, reason rules.FailureClass) (rules.Value, *rules.Failure) {
	if refused := checkMode(route, j.cred); refused != nil {
		return rules.Value{}, refused
	}
	if route.MaxAttempts < 1 || route.Timeout <= 0 || route.ArtifactID == "" {
		return rules.Value{}, routeConfig("invalid route identity, timeout or attempt limit")
	}
	if len(route.Steps) == 0 {
		return rules.Value{}, routeConfig("route " + route.ArtifactID + " has no provider refs")
	}
	var last *rules.Failure
	for i, step := range route.Steps {
		response, failure := u.runStep(ctx, call, j, route, step, reason)
		if failure == nil {
			return response, nil
		}
		last = failure
		if j.trace.terminal || i == len(route.Steps)-1 || j.budget > 0 || ctx.Err() != nil || call.Err() != nil || !slices.Contains(step.TryNextOn, failure.Class) {
			break
		}
		reason = failure.Class
	}
	return rules.Value{}, last
}

// runStep calls one provider up to the route's attempt bound. Every call that reached the
// provider is added to the trace, whatever came back: each one may have been paid for.
func (u *unit) runStep(ctx context.Context, call apix.Call, j job, route PlanRoute, step Step, reason rules.FailureClass) (rules.Value, *rules.Failure) {
	byok := j.cred.Mode == BYOK
	if refused := u.stepAllowed(step, j.cred); refused != nil {
		return rules.Value{}, refused
	}
	// Read usage against the same owner-scoped request sent to the provider.
	if j.prepare != nil {
		step.Request = j.prepare(step.Request)
	}
	attempts := route.MaxAttempts
	if j.budget > 0 {
		if attempts = min(attempts, j.budget-len(j.trace.attempts)); attempts <= 0 {
			failure := rules.InvalidRequest("provider attempt budget exhausted", "")
			return rules.Value{}, &failure
		}
	}
	ordinal := 0
	if step.Flex != nil && j.budget == 0 {
		response, failure, used, standard := u.runFlex(ctx, call, j, route, step, reason)
		if !standard {
			return response, failure
		}
		ordinal = used
	}
	var last *rules.Failure
	for retry := 1; retry <= attempts; retry++ {
		remaining := j.deadline.Sub(u.ports.Clock.Now())
		if remaining < time.Millisecond || ctx.Err() != nil || call.Err() != nil {
			return rules.Value{}, &rules.Failure{Code: rules.CodeProviderFailure, Class: rules.TimeoutBeforeOutput, Message: "provider request deadline exhausted"}
		}
		response, fault := u.dispatch(ctx, call, j, route, step, reason, ordinal+retry, remaining)
		if fault == nil {
			return response, nil
		}
		failure := rules.FromProviderFault(*fault, byok)
		last = &failure
		if ctx.Err() != nil || call.Err() != nil || !rules.Retryable(fault.Class) || !u.pause(ctx, call, *fault, retry, attempts, j.deadline) {
			break
		}
	}
	return rules.Value{}, last
}

// runFlex returns standard=true only when policy allows another paid attempt.
func (u *unit) runFlex(ctx context.Context, call apix.Call, j job, route PlanRoute, step Step, reason rules.FailureClass) (rules.Value, *rules.Failure, int, bool) {
	flex := step.Flex
	end := j.deadline.Add(flex.Window - route.Timeout)
	step.Request = step.Request.With("service_tier", rules.String("flex"))
	for n := 1; ; n++ {
		left := end.Sub(u.ports.Clock.Now())
		if !flex.Allows(left) {
			return rules.Value{}, nil, n - 1, true
		}
		response, fault := u.dispatch(ctx, call, j, route, step, reason, n, left)
		if fault == nil {
			return response, nil, n, false
		}
		decision := flex.After(*fault, n, end.Sub(u.ports.Clock.Now()), u.ports.Entropy.Jitter())
		if ctx.Err() == nil && call.Err() == nil {
			if decision.Standard {
				return rules.Value{}, nil, n, true
			}
			if decision.Retry && u.waitForRetry(ctx, call, decision.Wait) {
				continue
			}
		}
		j.trace.terminal = true
		failure := rules.FromProviderFault(*fault, j.cred.Mode == BYOK)
		return rules.Value{}, &failure, n, false
	}
}

// dispatch records exactly one attempt, including cancellations and malformed responses.
func (u *unit) dispatch(ctx context.Context, call apix.Call, j job, route PlanRoute, step Step, reason rules.FailureClass, retry int, remaining time.Duration) (rules.Value, *rules.ProviderFault) {
	attempt := rules.Attempt{CacheablePrefixTokens: step.CacheablePrefixTokens,
		Provider: step.Ref.Provider, ConfiguredModel: step.Ref.Model, RouteArtifactID: route.ArtifactID,
		FallbackReason: string(reason), RetryOrdinal: retry, LaneID: j.lane,
	}
	var fault *rules.ProviderFault
	if j.stream != nil {
		j.stream.events, fault = u.ports.Streams.OpenChat(ctx, call, step, j.cred, remaining)
		if fault == nil {
			attempt.CacheMode = rules.ChatCacheMode(step.Request)
			j.stream.attempt = attempt
			j.stream.cacheRequested = rules.CacheRequested(step.Request)
			return rules.Value{}, nil
		}
	} else {
		var response rules.Value
		response, fault = j.send(ctx, call, step, j.cred, remaining)
		if fault == nil {
			receipt, cacheMode, ok := j.read(step, response)
			if ok {
				attempt.Outcome, attempt.ErrorClass, attempt.Receipt, attempt.CacheMode = rules.OutcomeSuccess, "none", receipt, cacheMode
				j.trace.add(attempt, "")
				return response, nil
			}
			// A 200 that is not the promised shape is a provider fault, not a result.
			fault = &rules.ProviderFault{Class: rules.Provider5xxOmiPaid, UpstreamStatus: 200}
		}

	}
	if ctx.Err() != nil || call.Err() != nil {
		attempt.Outcome, attempt.ErrorClass = rules.OutcomeCancelled, "client_cancelled"
		j.trace.add(attempt, rules.UsageIndeterminate)
		return rules.Value{}, fault
	}
	attempt.Outcome, attempt.ErrorClass = rules.OutcomeError, string(fault.Class)
	j.trace.add(attempt, rules.UsageIndeterminate)
	return rules.Value{}, fault
}

// stepAllowed refuses a step before any call: an unwired provider, or a BYOK request with
// no key for it. A BYOK request is never answered by spending a company key.
func (u *unit) stepAllowed(step Step, cred Credentials) *rules.Failure {
	provider := step.Ref.Provider
	if !u.ports.Providers.Known(provider) {
		if cred.Mode == BYOK {
			return &rules.Failure{
				Code: rules.CodeProviderAuthFailure, Class: rules.BYOKUnsupportedProvider,
				Message: "BYOK provider is not supported for this route: " + provider, Param: "provider", HasParam: true,
			}
		}
		return routeConfig("provider is not supported for this route: " + provider)
	}
	if _, ok := cred.Key(provider); cred.Mode == BYOK && !ok {
		return &rules.Failure{
			Code: rules.CodeProviderAuthFailure, Class: rules.MissingBYOKKey,
			Message: "BYOK key is required for provider " + provider, Param: "credentials", HasParam: true,
		}
	}
	return nil
}

// pause waits out a managed 429 before the next attempt and reports whether to go on.
func (u *unit) pause(ctx context.Context, call apix.Call, fault rules.ProviderFault, retry, attempts int, deadline time.Time) bool {
	if retry >= attempts {
		return false
	}
	if !rules.ShouldPause(fault, retry, attempts) {
		return true
	}
	wait := rules.Backoff(retry, fault, deadline.Sub(u.ports.Clock.Now()), u.ports.Entropy.Jitter())
	if wait <= 0 {
		return true
	}
	return u.waitForRetry(ctx, call, wait)
}

func (u *unit) waitForRetry(ctx context.Context, call apix.Call, wait time.Duration) bool {
	select {
	case <-ctx.Done():
		return false
	case <-u.ports.Clock.After(wait):
		return ctx.Err() == nil && call.Err() == nil
	}
}

// checkMode refuses a route whose credential policy does not fit the request.
func checkMode(route PlanRoute, cred Credentials) *rules.Failure {
	if cred.Mode == BYOK {
		if route.AllowsBYOKToOmiFallback {
			return routeConfig("route " + route.ArtifactID + " must not allow BYOK to Omi-paid fallback")
		}
		return nil
	}
	if route.PaidBy != cred.Mode {
		return routeConfig("route " + route.ArtifactID + " credential mode does not match request context")
	}
	return nil
}

func routeConfig(message string) *rules.Failure {
	return &rules.Failure{
		Code: rules.CodeInvalidRouteConfig, Class: rules.InvalidConfig, Message: message,
	}
}

// scopeCache binds a caller's prompt cache key to the owner before it leaves the gateway,
// so two owners that pick the same key can not land on one provider cache entry. A request
// with no owner may not use a routing key at all.
func scopeCache(request rules.Value, caller rules.Caller) rules.Value {
	// The policy plane's private annotation never leaves the gateway.
	request = without(request, "_gateway_cache_policy")
	key, ok := request.Get("prompt_cache_key")
	if !ok || key.Kind != rules.KindString {
		return request
	}
	owner, owned := rules.CacheOwnerScope(caller)
	if !owned {
		options := rules.Value{Kind: rules.KindObject, Obj: []rules.Member{
			{Key: "mode", Val: rules.String("explicit")}, {Key: "ttl", Val: rules.String("30m")},
		}}
		return without(request, "prompt_cache_key").With("prompt_cache_options", options)
	}
	sum := sha256.Sum256(rules.PromptCacheKeyDocument(owner, key.Str))
	return request.With("prompt_cache_key", rules.String(hex.EncodeToString(sum[:])))
}

func without(v rules.Value, key string) rules.Value {
	out := rules.Value{Kind: v.Kind, Obj: make([]rules.Member, 0, len(v.Obj))}
	for _, member := range v.Obj {
		if member.Key != key {
			out.Obj = append(out.Obj, member)
		}
	}
	return out
}

// entries prices the trace into ledger entries.
func (u *unit) entries(inv rules.Invocation, tr *trace) []LedgerEntry {
	out := make([]LedgerEntry, 0, len(tr.attempts))
	for _, attempt := range tr.attempts {
		ref := ProviderRef{Provider: attempt.Provider, Model: attempt.ConfiguredModel}
		out = append(out, LedgerEntry{
			Invocation: inv, Attempt: attempt, Priced: u.ports.Resolver.Price(ref, attempt.Receipt, attempt.Status, inv.Payer),
		})
	}
	return out
}

// record writes an unkeyed request's attempts to the ledger and counts what became of them.
// The response has already been earned: a refused or failed write never changes it.
func (u *unit) record(ctx context.Context, call apix.Call, owner string, entries []LedgerEntry) {
	if len(entries) == 0 {
		return
	}
	delivery := DeliveryDisabled
	if u.cfg.AccountingEnabled {
		delivery = u.ports.Ledger.Record(ctx, call, owner, entries)
	}
	u.ports.Observer.Ledger(delivery, len(entries))
}
