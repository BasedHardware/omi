package apix_test

import (
	"context"
	"errors"
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type testFence func(method, pattern string, policy apix.Policy) (apix.Admit, error)

func (testFence) Name() string { return "fixture" }

func (f testFence) For(method, pattern string, policy apix.Policy) (apix.Admit, error) {
	return f(method, pattern, policy)
}

func withFences(fences ...apix.Fence) benchOption {
	return withConfig(func(c *apix.Config) { c.Fences = fences })
}

func TestFencesRunAfterGateInConfigOrder(t *testing.T) {
	t.Parallel()
	const path = "/v1/things"
	const header = "X-BYOK-OpenAI"
	const raw = "fixture\xe9"

	bindings, requests := 0, 0
	first := testFence(func(method, pattern string, p apix.Policy) (apix.Admit, error) {
		bindings++
		var admit apix.Admit
		if pattern == path {
			if method != http.MethodPost || p.BYOK != apix.BYOKRecovery {
				t.Error("fence did not receive the mounted method and BYOK mode")
			}
			admit = func(_ context.Context, p apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
				requests++
				if p.Tenant != testUID || p.Class != apix.AuthAdminKeyUID {
					t.Error("fence did not receive the accepting principal")
				}
				if in.Body != nil || in.Header(header) != raw {
					t.Error("fence did not receive the original header bytes and a nil body")
				}
				p.Keys = []string{"openai"}
				return p, nil
			}
		}
		return admit, nil
	})
	second := testFence(func(_, pattern string, _ apix.Policy) (apix.Admit, error) {
		var admit apix.Admit
		if pattern == path {
			admit = func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
				p.Keys = append(p.Keys, "openrouter")
				return p, nil
			}
		}
		return admit, nil
	})
	handle := func(_ context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		if in.Header(header) != "" {
			t.Error("handler received an unlisted header")
		}
		return apix.Output{Body: map[string]any{"keys": call.Principal().Keys, "body": string(in.Body)}}, nil
	}

	policy := limitedPolicy(apix.OutageRefuse)
	policy.BYOK = apix.BYOKRecovery
	b := newBench(t, unitOf(route(http.MethodPost, path, policy, handle),
		route(http.MethodGet, "/v1/unfenced", userPolicy(), handle)), withFences(first, second))
	req := request{method: http.MethodPost, path: path, body: "original body", headers: map[string]string{header: raw}}
	if got := b.do(t, req); got.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated request answered %d", got.Code)
	}
	req.uid = testUID
	b.gate.set(testUID, apix.Marker{Exists: true, Status: "pending_deletion"})
	if got := b.do(t, req); got.Code != http.StatusForbidden {
		t.Fatalf("blocked tenant answered %d", got.Code)
	}
	if requests != 0 || len(b.limiter.keys) != 0 {
		t.Fatal("a refused request reached a fence or spent a rate slot")
	}
	b.gate.set(testUID, apix.Marker{})
	for range 2 {
		got := b.do(t, req)
		want := map[string]any{"keys": []string{"openai", "openrouter"}, "body": req.body}
		if got.Code != http.StatusOK || !sameBody(t, got.Body.Bytes(), want) {
			t.Fatalf("fenced route answered %d %s", got.Code, got.Body)
		}
	}
	got := b.do(t, request{method: http.MethodGet, path: "/v1/unfenced", uid: testUID})
	if got.Code != http.StatusOK || !sameBody(t, got.Body.Bytes(), map[string]any{"keys": nil, "body": ""}) {
		t.Fatalf("unfenced route answered %d %s", got.Code, got.Body)
	}
	if bindings != 2 || requests != 2 || len(b.limiter.keys) != 2 {
		t.Fatalf("got %d bindings, %d fence requests and %d slots", bindings, requests, len(b.limiter.keys))
	}
}

func TestFenceRefusalStopsAdmission(t *testing.T) {
	t.Parallel()
	refuse := testFence(func(string, string, apix.Policy) (apix.Admit, error) {
		return func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
			return apix.Principal{}, &apix.Error{Status: http.StatusForbidden, Reason: apix.ReasonBYOKKeyMissing, Detail: "missing provider"}
		}, nil
	})
	later := testFence(func(string, string, apix.Policy) (apix.Admit, error) {
		return func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
			t.Error("later fence ran after refusal")
			return p, nil
		}, nil
	})
	const path = "/v1/things"
	handle := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		t.Error("handler ran after refusal")
		return apix.Output{}, nil
	}
	b := newBench(t, unitOf(route(http.MethodPost, path, limitedPolicy(apix.OutageRefuse), handle)), withFences(refuse, later))
	got := b.do(t, request{method: http.MethodPost, path: path, uid: testUID})
	if got.Code != http.StatusForbidden || !sameBody(t, got.Body.Bytes(), detailOf("missing provider")) {
		t.Fatalf("fence refusal answered %d %s", got.Code, got.Body)
	}
	if len(b.limiter.keys) != 0 || b.requests(t, "things", path, http.MethodPost, "4xx", apix.ReasonBYOKKeyMissing) != 1 {
		t.Fatal("fence refusal spent a rate slot or lost its reason")
	}
}

func TestFenceCannotChangeAuthenticatedPrincipal(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		mutate func(*apix.Principal)
		refuse *apix.Error
	}{
		{name: "tenant UID", mutate: func(p *apix.Principal) { p.Tenant = "other-tenant" }},
		{name: "auth class", mutate: func(p *apix.Principal) { p.Class = apix.AuthAdminKeyUID }},
		{name: "rate key", mutate: func(p *apix.Principal) { p.RateKey = "other-key" }},
		{name: "replace scopes", mutate: func(p *apix.Principal) { p.Scopes = nil }},
		{name: "edit scopes in place", mutate: func(p *apix.Principal) { p.Scopes[0] = "things.write" }},
		{
			name: "tenant UID with refusal", mutate: func(p *apix.Principal) { p.Tenant = "other-tenant" },
			refuse: &apix.Error{Status: http.StatusForbidden, Reason: apix.ReasonForbidden, Detail: "denied"},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fence := testFence(func(string, string, apix.Policy) (apix.Admit, error) {
				return func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
					tc.mutate(&p)
					return p, tc.refuse
				}, nil
			})
			const path = "/v1/things"
			auth := keyAuth{principal: apix.Principal{Tenant: testUID, RateKey: "fixture", Scopes: []string{"things.read"}}}
			b := newBench(t, unitOf(route(http.MethodPost, path, limitedPolicy(apix.OutageRefuse), echo)),
				withAuth(apix.AuthFirebaseUser, auth), withFences(fence))
			got := b.do(t, request{method: http.MethodPost, path: path, uid: testUID})
			if tc.refuse != nil {
				if got.Code != http.StatusForbidden || !sameBody(t, got.Body.Bytes(), detailOf("denied")) || len(b.limiter.keys) != 0 {
					t.Fatalf("refusal answered %d %s, slots %v", got.Code, got.Body, b.limiter.keys)
				}
				return
			}
			if got.Code != http.StatusInternalServerError || !sameBody(t, got.Body.Bytes(), detailOf("Internal Server Error")) {
				t.Fatalf("principal mutation answered %d %s", got.Code, got.Body)
			}
			if len(b.limiter.keys) != 0 || auth.principal.Scopes[0] != "things.read" ||
				b.requests(t, "things", path, http.MethodPost, "5xx", apix.ReasonUnknown) != 1 {
				t.Fatal("principal mutation spent a rate slot, changed the authenticator's scopes, or lost the unknown reason")
			}
		})
	}
}

func TestFenceMountErrorLeavesUnitUnmounted(t *testing.T) {
	t.Parallel()
	fence := testFence(func(_, pattern string, _ apix.Policy) (apix.Admit, error) {
		if pattern == "/v1/wrong-mode" {
			return nil, errors.New("expected recovery mode")
		}
		return func(_ context.Context, p apix.Principal, _ apix.Input) (apix.Principal, *apix.Error) {
			return p, nil
		}, nil
	})
	unit := unitOf(route(http.MethodGet, "/v1/things", userPolicy(), echo),
		route(http.MethodGet, "/v1/wrong-mode", userPolicy(), echo))
	wantOneProblem(t, mountProblems(t, unit, withFences(fence)), "GET /v1/wrong-mode: fence fixture: expected recovery mode")

	invalid := userPolicy()
	invalid.BYOK = apix.BYOKMode(2)
	wantOneProblem(t, mountProblems(t, unitOf(route(http.MethodGet, "/v1/things", invalid, echo))), "invalid Policy.BYOK")
}
