package gateway

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

// These tests drive the unit's handlers directly with stand-in ports for the provider, the
// policy plane and the ledger. The keyed protocol is not tested here: it is tested against
// the real store on the Firestore emulator, in cmd/gatewayd and internal/adapters/gatewaystore.

const (
	testToken = "test-gateway-service-token"
	completed = `{"id":"chatcmpl-fake","object":"chat.completion","model":"provider-model",` +
		`"choices":[{"index":0,"message":{"role":"assistant","content":"synthetic"}}],` +
		`"usage":{"prompt_tokens":2,"completion_tokens":3,"total_tokens":5}}`
)

var testNow = time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC)

type outcome struct {
	body  string
	fault *rules.ProviderFault
	extra *rules.Member
}

// scripted is a provider that answers from a script and records what it was asked.
type scripted struct {
	script []outcome
	steps  []Step
	keys   []string
	known  []string
}

func (p *scripted) Known(provider string) bool {
	return len(p.known) == 0 || slices.Contains(p.known, provider)
}

func (p *scripted) Chat(_ context.Context, _ apix.Call, step Step, cred Credentials, _ time.Duration) (rules.Value, *rules.ProviderFault) {
	key, _ := cred.Key(step.Ref.Provider)
	p.steps, p.keys = append(p.steps, step), append(p.keys, key)
	next := outcome{body: completed}
	if len(p.script) > 0 {
		next, p.script = p.script[0], p.script[1:]
	}
	if next.fault != nil {
		return rules.Value{}, next.fault
	}
	value, err := rules.ParseJSON([]byte(next.body))
	if err != nil {
		return rules.Value{}, &rules.ProviderFault{Class: rules.Provider5xxOmiPaid}
	}
	if next.extra != nil {
		value.Obj = append(value.Obj, *next.extra)
	}
	return value, nil
}

func (p *scripted) Embed(ctx context.Context, call apix.Call, step Step, cred Credentials, timeout time.Duration) (rules.Value, *rules.ProviderFault) {
	return p.Chat(ctx, call, step, cred, timeout)
}

// table is a one-lane policy plane.
type table struct{ plan ChatPlan }

func (r table) Chat(rules.Value, ChatOptions) (ChatPlan, *rules.Failure) { return r.plan, nil }

func (r table) Embedding(rules.Value) (EmbeddingPlan, *rules.Failure) {
	return EmbeddingPlan{LaneID: r.plan.LaneID, Route: r.plan.Serving}, nil
}

func (table) Price(_ ProviderRef, receipt rules.Receipt, status rules.UsageStatus, _ rules.Payer) rules.Priced {
	if status != rules.UsageConfirmed {
		return rules.Priced{Status: rules.CostIndeterminate}
	}
	return rules.Priced{Status: rules.CostEstimated, MicroUSD: receipt.Usage.TotalTokens, HasCost: true}
}

func (table) Ready() Readiness { return Readiness{Lanes: []string{"lane"}} }

type recorder struct {
	written  [][]LedgerEntry
	delivery []Delivery
	reasons  []apix.Reason
	waits    []time.Duration
	now      time.Time
	step     time.Duration
}

func (r *recorder) Record(ctx context.Context, call apix.Call, _ string, entries []LedgerEntry) Delivery {
	if ctx.Err() != nil || call.Err() != nil {
		return DeliveryFailed
	}
	r.written = append(r.written, entries)
	return DeliveryWritten
}
func (r *recorder) Outcome(_ string, reason apix.Reason) { r.reasons = append(r.reasons, reason) }
func (r *recorder) Ledger(delivery Delivery, _ int)      { r.delivery = append(r.delivery, delivery) }
func (r *recorder) UUID() string                         { return "7d1f5c0a-93a1-4a52-8a41-0c2f6f1f3b10" }
func (r *recorder) Jitter() float64                      { return 0 }

// Now advances by step on every reading, so a test can run a deadline out.
func (r *recorder) Now() time.Time {
	r.now = r.now.Add(r.step)
	return r.now
}

func (r *recorder) After(d time.Duration) <-chan time.Time {
	r.waits = append(r.waits, d)
	ch := make(chan time.Time, 1)
	ch <- r.now
	return ch
}

func route(refs ...string) PlanRoute {
	out := PlanRoute{ArtifactID: "route-test", MaxAttempts: 1, Timeout: time.Minute, PaidBy: OmiPaid}
	for _, model := range refs {
		request := rules.Value{Kind: rules.KindObject, Obj: []rules.Member{
			{Key: "model", Val: rules.String(model)},
			{Key: "prompt_cache_key", Val: rules.String("shared-key")},
		}}
		out.Steps = append(out.Steps, Step{Ref: ProviderRef{Provider: "openai", Model: model}, Request: request})
	}
	return out
}

type fixture struct {
	unit     apix.Unit
	provider *scripted
	rec      *recorder
}

func build(plan ChatPlan, script ...outcome) fixture {
	provider, rec := &scripted{script: script}, &recorder{now: testNow}
	unit := New(Config{
		ServiceToken: testToken, AllowedCallers: []string{"backend"}, AccountingEnabled: true, BYOKProviders: []string{"openai"},
	}, Ports{Resolver: table{plan: plan}, Providers: provider, Ledger: rec, Entropy: rec, Observer: rec, Clock: rec})
	return fixture{unit: unit, provider: provider, rec: rec}
}

func input(headers map[string]string, body string) apix.Input {
	all := map[string]string{"authorization": "Bearer " + testToken, headerCaller: "backend", headerUserUID: "uid-test-1"}
	for name, value := range headers {
		all[strings.ToLower(name)] = value
	}
	return apix.Input{Header: func(name string) string { return all[strings.ToLower(name)] }, Body: []byte(body)}
}

func (f fixture) post(t *testing.T, pattern string, in apix.Input) (apix.Output, error) {
	t.Helper()
	for _, r := range f.unit.Routes {
		if r.Pattern == pattern && r.Method == methodPost {
			principal, refused := r.Verify(in, testNow)
			if refused != nil {
				return apix.Output{}, refused
			}
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal})
			return r.Handle(t.Context(), call, in)
		}
	}
	t.Fatalf("no POST %s", pattern)
	return apix.Output{}, nil
}

func text(t *testing.T, out apix.Output) string {
	t.Helper()
	body, ok := out.Body.(Body)
	if !ok {
		t.Fatalf("body is %T", out.Body)
	}
	return string(body)
}

func TestEveryReasonIsListedOnceAndEveryRouteDeclaresItsPolicy(t *testing.T) {
	t.Parallel()
	seen := make(map[apix.Reason]bool)
	for _, reason := range Reasons() {
		if seen[reason] || reason == "" {
			t.Errorf("reason %q is listed twice or empty", reason)
		}
		seen[reason] = true
	}
	unit := build(ChatPlan{}).unit
	if len(unit.Routes) != 6 {
		t.Fatalf("%d routes", len(unit.Routes))
	}
	for _, r := range unit.Routes {
		p := r.Policy
		if len(p.Auth) != 1 || p.Deletion == "" || p.RateLimit.Name == "" || p.Timeout == "" || p.MaxBodyBytes == 0 || p.Surface == "" || p.DataDomain == "" {
			t.Errorf("%s %s leaves part of its policy unset: %+v", r.Method, r.Pattern, p)
		}
		open := r.Pattern == RouteHealth
		if open != (r.Verify == nil) || open != (p.Auth[0] == apix.AuthNone) {
			t.Errorf("%s %s: only /health is open", r.Method, r.Pattern)
		}
		if slices.Contains(p.Headers, headerAuthorization) {
			t.Errorf("%s lists a credential header", r.Pattern)
		}
	}
}

func TestServiceAuthenticationNamesTheAssertedUserAsTenant(t *testing.T) {
	t.Parallel()
	verify := build(ChatPlan{}).unit.Routes[1].Verify
	principal, refused := verify(input(nil, ""), testNow)
	if refused != nil || principal.Tenant != "uid-test-1" || principal.Class != apix.AuthSignedToken {
		t.Fatalf("verify: %+v %v", principal, refused)
	}
	cases := []struct {
		name    string
		headers map[string]string
		status  int
		reason  apix.Reason
	}{
		{"a wrong token", map[string]string{"authorization": "Bearer other"}, 401, apix.ReasonUnauthenticated},
		{"a token that is a prefix of the right one", map[string]string{"authorization": "Bearer " + testToken[:8]}, 401, apix.ReasonUnauthenticated},
		{"no caller name", map[string]string{headerCaller: " "}, 403, apix.ReasonForbidden},
		{"a caller off the allow-list", map[string]string{headerCaller: "pusher"}, 403, apix.ReasonForbidden},
		{"a uid with a path separator", map[string]string{headerUserUID: "a/b"}, 403, apix.ReasonForbidden},
		{"a reserved document id as uid", map[string]string{headerUserUID: "__x__"}, 403, apix.ReasonForbidden},
	}
	for _, tc := range cases {
		if _, refused := verify(input(tc.headers, ""), testNow); refused == nil || refused.Status != tc.status || refused.Reason != tc.reason {
			t.Errorf("%s: %+v", tc.name, refused)
		}
	}
	unset := New(Config{}, Ports{Entropy: &recorder{now: testNow}}).Routes[1].Verify
	if _, refused := unset(input(nil, ""), testNow); refused == nil || refused.Status != 503 {
		t.Errorf("a gateway with no token configured must refuse every caller: %+v", refused)
	}
}

func TestHandlerRefusesCallerDifferentFromVerifiedPrincipal(t *testing.T) {
	t.Parallel()
	f := build(ChatPlan{})
	for _, route := range f.unit.Routes {
		if route.Pattern != RouteChat {
			continue
		}
		principal, refused := route.Verify(input(nil, ""), testNow)
		if refused != nil {
			t.Fatal(refused)
		}
		call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal})
		_, err := route.Handle(t.Context(), call, input(map[string]string{headerUserUID: "other"}, "{}"))
		var denial *apix.Error
		if !errors.As(err, &denial) || denial.Status != 403 || len(f.provider.steps) != 0 {
			t.Fatalf("changed caller: %v", err)
		}
		return
	}
	t.Fatal("chat route missing")
}

func TestAManaged429IsRetriedAfterItsBackoffAndEveryAttemptIsPriced(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	plan.Serving.MaxAttempts = 3
	f := build(plan,
		outcome{fault: &rules.ProviderFault{Class: rules.Provider429OmiPaid, RetryAfterSeconds: 7, HasRetryAfter: true}},
		outcome{fault: &rules.ProviderFault{Class: rules.Provider5xxOmiPaid}},
	)
	out, err := f.post(t, RouteChat, input(nil, `{"model":"lane"}`))
	if err != nil || out.Reason != apix.ReasonOK || out.Status != 200 || !strings.Contains(text(t, out), `"model":"lane"`) {
		t.Fatalf("chat: %+v %v", out, err)
	}
	if len(f.rec.waits) != 1 || f.rec.waits[0] != 7*time.Second {
		t.Fatalf("only the 429 waits, for its Retry-After: %v", f.rec.waits)
	}
	if len(f.rec.written) != 1 || len(f.rec.written[0]) != 3 {
		t.Fatalf("ledger: %+v", f.rec.written)
	}
	last := f.rec.written[0][2]
	if last.Attempt.Ordinal != 3 || last.Attempt.RetryOrdinal != 3 || last.Priced.MicroUSD != 5 || f.rec.written[0][0].Priced.HasCost {
		t.Fatalf("attempts: %+v", f.rec.written[0])
	}
}

func TestARequestPastItsDeadlineCallsNoProvider(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	plan.Serving.MaxAttempts, plan.Serving.Timeout = 5, 3*time.Second
	f := build(plan, outcome{fault: &rules.ProviderFault{Class: rules.TimeoutBeforeOutput}}, outcome{fault: &rules.ProviderFault{Class: rules.TimeoutBeforeOutput}})
	f.rec.step = time.Second
	out, err := f.post(t, RouteChat, input(nil, `{"model":"lane"}`))
	if err != nil || out.Reason != ReasonProviderFailed || out.Status != 502 || !strings.Contains(text(t, out), "provider request deadline exhausted") {
		t.Fatalf("chat: %+v %v", out, err)
	}
	if len(f.provider.steps) >= 5 {
		t.Fatalf("the provider was called %d times after the budget ran out", len(f.provider.steps))
	}
}

func TestTheLastKnownGoodRouteAnswersOnlyTheFailuresItIsListedFor(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{
		LaneID: "lane", Model: "lane", Serving: route("m1"), LastKnownGood: route("m-lkg"), HasLKG: true,
		LKGOn: []rules.FailureClass{rules.Provider5xxOmiPaid},
	}
	plan.LastKnownGood.ArtifactID = "route-lkg"
	f := build(plan, outcome{fault: &rules.ProviderFault{Class: rules.Provider5xxOmiPaid}})
	out, err := f.post(t, RouteChat, input(nil, `{"model":"lane"}`))
	if err != nil || out.Status != 200 || len(f.provider.steps) != 2 || f.provider.steps[1].Ref.Model != "m-lkg" {
		t.Fatalf("fallback to last-known-good: %+v %v %+v", out, err, f.provider.steps)
	}
	if got := f.rec.written[0][1].Attempt.FallbackReason; got != string(rules.Provider5xxOmiPaid) {
		t.Fatalf("fallback reason %q", got)
	}
	f = build(plan, outcome{fault: &rules.ProviderFault{Class: rules.ProviderInvalidRequest}})
	out, err = f.post(t, RouteChat, input(nil, `{"model":"lane"}`))
	if err != nil || out.Status != 400 || len(f.provider.steps) != 1 {
		t.Fatalf("a refusal must not be retried elsewhere: %+v %v", out, err)
	}
}

func TestAForwardedKeyIsNeverReplacedByACompanyKey(t *testing.T) {
	t.Parallel()
	byok := map[string]string{"x-omi-byok-openai-key": "byok-test-key"}
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	plan.Serving.AllowsBYOKToOmiFallback = true
	f := build(plan)
	if out, err := f.post(t, RouteChat, input(byok, `{"model":"lane"}`)); err != nil || out.Status != 503 || len(f.provider.steps) != 0 {
		t.Fatalf("a route that would fall back to a company key: %+v %v", out, err)
	}
	plan.Serving = route("m1")
	plan.Serving.Steps[0].Ref.Provider = "anthropic"
	f = build(plan)
	out, err := f.post(t, RouteChat, input(byok, `{"model":"lane"}`))
	if err != nil || out.Status != 401 || !strings.Contains(text(t, out), `"failure_class":"missing_byok_key"`) || len(f.provider.steps) != 0 {
		t.Fatalf("a BYOK request with no key for the route's provider: %+v %v", out, err)
	}
	plan.Serving = route("m1")
	f = build(plan)
	if out, err := f.post(t, RouteChat, input(byok, `{"model":"lane"}`)); err != nil || out.Status != 200 || f.provider.keys[0] != "byok-test-key" {
		t.Fatalf("byok: %+v %v", out, err)
	}
	if f.rec.written[0][0].Invocation.Payer != rules.PayerBYOK {
		t.Fatal("a BYOK attempt was recorded as company-paid")
	}
	f = build(plan)
	f.provider.known = []string{"other"}
	if out, err := f.post(t, RouteChat, input(nil, `{"model":"lane"}`)); err != nil || out.Status != 503 || len(f.provider.steps) != 0 {
		t.Fatalf("a provider that is not wired: %+v %v", out, err)
	}
}

func TestAPromptCacheKeyIsBoundToItsOwner(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	sent := func(headers map[string]string) (string, bool) {
		f := build(plan)
		if _, err := f.post(t, RouteChat, input(headers, `{"model":"lane"}`)); err != nil {
			t.Fatal(err)
		}
		key, ok := f.provider.steps[0].Request.Get("prompt_cache_key")
		return key.Str, ok
	}
	first, _ := sent(nil)
	second, _ := sent(map[string]string{headerUserUID: "uid-test-2"})
	tenant, _ := sent(map[string]string{headerTenantID: "tenant-test"})
	if len(first) != 64 || first == "shared-key" || first == second || first == tenant {
		t.Fatalf("the provider cache key must differ per owner and tenant: %q %q %q", first, second, tenant)
	}
	if _, ok := sent(map[string]string{headerUserUID: ""}); ok {
		t.Fatal("a request with no owner kept a routing key")
	}
}

func TestAnUnexpectedFaultIsAnErrorForTheShellNotAnInventedAnswer(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	f := build(plan, outcome{body: completed, extra: &rules.Member{Key: "broken", Val: rules.Value{Kind: rules.Kind(99)}}})
	out, err := f.post(t, RouteChat, input(nil, `{"model":"lane"}`))
	var known *apix.Error
	if err == nil || errors.As(err, &known) || out.Status != 0 {
		t.Fatalf("want a plain error the shell reports as 500 unknown, got %+v %v", out, err)
	}
	if len(f.rec.written) != 1 {
		t.Fatal("the paid attempt behind the fault was not recorded")
	}
}

func TestTheLedgerSwitchAlsoControlsUnownedAttempts(t *testing.T) {
	t.Parallel()
	plan := ChatPlan{LaneID: "lane", Model: "lane", Serving: route("m1")}
	f := build(plan)
	if _, err := f.post(t, RouteChat, input(map[string]string{headerUserUID: ""}, `{"model":"lane"}`)); err != nil {
		t.Fatal(err)
	}
	if len(f.rec.written) != 1 || len(f.rec.written[0]) != 1 || f.rec.written[0][0].Invocation.Caller.UserUID != "" || len(f.rec.delivery) != 1 || f.rec.delivery[0] != DeliveryWritten {
		t.Fatalf("an unowned attempt: %+v %v", f.rec.written, f.rec.delivery)
	}
	provider, rec := &scripted{}, &recorder{now: testNow}
	off := New(Config{ServiceToken: testToken, AllowedCallers: []string{"backend"}}, Ports{
		Resolver: table{plan: plan}, Providers: provider, Ledger: rec, Entropy: rec, Observer: rec, Clock: rec,
	})
	g := fixture{unit: off, provider: provider, rec: rec}
	if _, err := g.post(t, RouteEmbeddings, input(nil, `{"model":"lane","input":"x"}`)); err != nil {
		t.Fatal(err)
	}
	if len(rec.written) != 0 || len(rec.delivery) != 1 || rec.delivery[0] != DeliveryDisabled {
		t.Fatalf("accounting switched off: %+v %v", rec.written, rec.delivery)
	}
	if !slices.Equal(Deliveries(), []Delivery{DeliveryWritten, DeliveryDuplicate, DeliveryAccountDeleted, DeliveryFailed, DeliveryDisabled}) {
		t.Fatal("the delivery set changed")
	}
}

func TestInvalidFallbackDoesNotDispatchOrCreateLedgerEntry(t *testing.T) {
	for _, same := range []bool{true, false} {
		plan := ChatPlan{Serving: route("m1"), LastKnownGood: route("m2"), HasLKG: true, LKGOn: []rules.FailureClass{rules.Provider5xxOmiPaid}}
		if !same {
			plan.LastKnownGood.ArtifactID = "different"
			plan.LastKnownGood.PaidBy = BYOK
		}
		f := build(plan, outcome{fault: &rules.ProviderFault{Class: rules.Provider5xxOmiPaid}})
		out, err := f.post(t, RouteChat, input(nil, "{}"))
		if err != nil || out.Status < 500 || len(f.provider.steps) != 1 || len(f.rec.written) != 1 || len(f.rec.written[0]) != 1 {
			t.Fatalf("same=%t status=%d calls=%d err=%v", same, out.Status, len(f.provider.steps), err)
		}
	}
}

func TestNoDispatchWithoutValidAttemptAndTimeBudget(t *testing.T) {
	for _, change := range []func(*PlanRoute){
		func(r *PlanRoute) { r.MaxAttempts = 0 }, func(r *PlanRoute) { r.Timeout = time.Microsecond }, func(r *PlanRoute) { r.ArtifactID = "" }} {
		plan := ChatPlan{Serving: route("m1")}
		change(&plan.Serving)
		f := build(plan)
		out, err := f.post(t, RouteChat, input(nil, "{}"))
		if err != nil || out.Status < 500 || len(f.provider.steps) != 0 || len(f.rec.written) != 0 {
			t.Fatalf("status=%d calls=%d err=%v", out.Status, len(f.provider.steps), err)
		}
	}
}

func TestOwnerlessRequestDisablesCacheOnWireAndLedger(t *testing.T) {
	f := build(ChatPlan{Serving: route("m1")})
	out, err := f.post(t, RouteChat, input(map[string]string{headerUserUID: ""}, "{}"))
	if err != nil || out.Status != 200 {
		t.Fatal(out.Status, err)
	}
	options, _ := f.provider.steps[0].Request.Get("prompt_cache_options")
	mode, _ := options.Get("mode")
	ttl, _ := options.Get("ttl")
	if mode.Str != "explicit" || ttl.Str != "30m" || f.rec.written[0][0].Attempt.CacheMode != "none" {
		t.Fatal("cache mode must reflect the ownerless provider request")
	}
}

type cancelClock struct {
	*recorder
	cancel context.CancelFunc
}

func (c cancelClock) After(time.Duration) <-chan time.Time {
	c.cancel()
	return time.After(time.Second)
}
func TestCancellationInterruptsManagedBackoff(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	rec := &recorder{now: testNow}
	u := unit{ports: Ports{Clock: cancelClock{rec, cancel}, Entropy: rec}}
	if u.pause(ctx, apixtest.NewCall(t.Context(), t, apixtest.Spec{}), rules.ProviderFault{Class: rules.Provider429OmiPaid}, 1, 2, testNow.Add(time.Minute)) {
		t.Fatal("retry after cancellation")
	}
}

type disconnectStream struct{ cancel context.CancelFunc }

func (s disconnectStream) Next() (string, error)       { return "{}", nil }
func (s disconnectStream) Close()                      {}
func (s disconnectStream) Write(p []byte) (int, error) { return len(p), nil }
func (s disconnectStream) Flush() error                { s.cancel(); return context.Canceled }

func TestDisconnectStillRecordsStreamAttempt(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{})
	rec := &recorder{}
	u := &unit{cfg: Config{AccountingEnabled: true}, ports: Ports{Resolver: table{}, Ledger: rec, Observer: rec}}
	conn := disconnectStream{cancel}
	s := chatStream{unit: u, owner: "test-owner", trace: &trace{}, events: conn}
	if err := s.write(ctx, call, conn); !errors.Is(err, context.Canceled) || call.Err() == nil {
		t.Fatal("expected disconnect")
	}
	if len(rec.written) != 1 || len(rec.written[0]) != 1 || rec.written[0][0].Attempt.Outcome != rules.OutcomeCancelled {
		t.Fatalf("ledger: %+v", rec.written)
	}
}
