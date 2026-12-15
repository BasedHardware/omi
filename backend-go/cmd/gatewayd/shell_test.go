package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders/providertest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewaystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/gatewaytest"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The apix shell is not built yet (Server.Mount returns an error), so these tests serve the
// unit through a test-only front that does the least a shell must: match the route, run
// the route's verifier, hand the handler its input and write what it returns. It proves the
// unit's behaviour over real HTTP, a real Firestore emulator and a loopback provider; it
// proves nothing about the shell.

const (
	testToken  = "test-gateway-service-token"
	testSecret = "synthetic-idempotency-secret-0123456789abcdef"
	testUID    = "uid-test-1"
	testLane   = "omi:auto:conv-structure"
	embedLane  = "omi:embedding:test"
)

type rig struct {
	t        *testing.T
	url      string
	provider *providertest.Fake
	bench    docstoretest.Bench
}

func lanes() map[string]gatewaytest.Lane {
	return map[string]gatewaytest.Lane{
		testLane:  {Provider: "openai", Model: "provider-model", MaxAttempts: 1},
		embedLane: {Provider: "openai", Model: "provider-embedding", MaxAttempts: 1},
	}
}

// start serves the gateway unit over the emulator and a scripted fake provider.
func start(t *testing.T, table map[string]gatewaytest.Lane, script ...providertest.Reply) rig {
	t.Helper()
	return startAt(t, nil, clock.System{}, table, providertest.Reply{Status: 200, Body: providertest.ChatCompletion}, script...)
}

// startAt is start with the clock and the provider's fallback answer chosen by the test.
func startAt(t *testing.T, injected *atomic.Bool, clk clock.Clock, table map[string]gatewaytest.Lane, fallback providertest.Reply, script ...providertest.Reply) rig {
	t.Helper()
	bench := docstoretest.Open(t)
	provider := providertest.Start(t, fallback, script...)
	store, err := gatewaystore.New(bench.Store, gatewaystore.Config{Secret: testSecret, Plans: plans()}, clk, rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	providers, err := gatewayproviders.New(gatewayproviders.Config{Endpoints: map[string]gatewayproviders.Endpoint{
		"openai": {BaseURL: provider.URL + "/v1", APIKey: "test-provider-key"},
	}}, &http.Client{})
	if err != nil {
		t.Fatal(err)
	}
	observer, err := newObserver(prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	unit := gateway.New(gateway.Config{
		ServiceToken: testToken, AllowedCallers: []string{"backend"}, KeyedEnabled: true, KeyedEnvironment: "local",
		AccountingEnabled: true, Lanes: desktopLanes(), ClientPlatforms: clientPlatforms(), BYOKProviders: byokProviders(),
	}, gateway.Ports{
		Resolver: gatewaytest.Resolver{Lanes: table, MicroUSDPerToken: 3}, Providers: providers, Operations: store,
		Ledger: store, Entropy: entropy{}, Observer: observer, Clock: clk,
	})
	handler := front(t, unit)
	if injected != nil {
		for i := range unit.Routes {
			unit.Routes[i].Handle = func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				injected.Store(true)
				panic("injected handler fault")
			}
		}
		handler = apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: clk}).Handler()
	}
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	return rig{t: t, url: server.URL, provider: provider, bench: bench}
}

// front is the test-only stand-in for apix.Server.
func front(t *testing.T, unit apix.Unit) http.Handler {
	t.Helper()
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		route, path, ok := match(unit, r)
		if !ok {
			http.NotFound(w, r)
			return
		}
		in := apix.Input{
			Path:  func(name string) string { return path[name] },
			Query: func(name string) []string { return r.URL.Query()[name] },
			// Repeated headers are combined the way HTTP combines them, so a request with
			// two Idempotency-Key headers does not pass as one key.
			Header: func(name string) string { return strings.Join(r.Header.Values(name), ", ") },
		}
		if route.Policy.MaxBodyBytes != apix.BodyNone {
			body, readErr := io.ReadAll(io.LimitReader(r.Body, route.Policy.MaxBodyBytes))
			if readErr != nil {
				http.Error(w, "request body unavailable", http.StatusBadRequest)
				return
			}
			in.Body = body
		}
		principal := apix.Principal{Class: apix.AuthNone}
		if route.Verify != nil {
			verified, refused := route.Verify(in, time.Now())
			if refused != nil {
				writeError(t, w, refused)
				return
			}
			principal = verified
		}
		call := apix.CallForTest(t, apix.TestCall{
			Principal: principal, IdempotencyKey: r.Header.Get("Idempotency-Key"), Unit: unit.Name,
			Method: route.Method, Pattern: route.Pattern,
		})
		out, err := route.Handle(r.Context(), call, in)
		var refused *apix.Error
		switch {
		case errors.As(err, &refused):
			writeError(t, w, refused)
		case err != nil:
			writeError(t, w, &apix.Error{Status: 500, Reason: apix.ReasonUnknown, Detail: "Internal Server Error"})
		default:
			write(t, w, out.Status, out.Header, out.Body)
		}
	})
}

func match(unit apix.Unit, r *http.Request) (apix.Route, map[string]string, bool) {
	got := strings.Split(r.URL.Path, "/")
	for _, route := range unit.Routes {
		want := strings.Split(route.Pattern, "/")
		if route.Method != r.Method || len(want) != len(got) {
			continue
		}
		path, ok := map[string]string{}, true
		for i := range want {
			switch {
			case strings.HasPrefix(want[i], "{"):
				path[strings.Trim(want[i], "{}")] = got[i]
			case want[i] != got[i]:
				ok = false
			}
		}
		if ok {
			return route, path, true
		}
	}
	return apix.Route{}, nil, false
}

func writeError(t *testing.T, w http.ResponseWriter, e *apix.Error) {
	t.Helper()
	write(t, w, e.Status, e.Header, map[string]any{"detail": e.Detail})
}

func write(t *testing.T, w http.ResponseWriter, status int, header map[string]string, body any) {
	t.Helper()
	raw, rawBody := body.(gateway.Body)
	if !rawBody {
		encoded, err := json.Marshal(body)
		if err != nil {
			t.Error(err)
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		raw = encoded
	}
	for name, value := range header {
		w.Header().Set(name, value)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if _, err := w.Write(raw); err != nil {
		t.Error(err)
	}
}

type reply struct {
	status int
	header http.Header
	body   string
}

// do sends one request as the backend service acting for testUID. Extra headers come in
// name, value pairs; an empty value removes a default header.
func (g rig) do(method, path, body string, headers ...string) reply {
	g.t.Helper()
	request, err := http.NewRequestWithContext(g.t.Context(), method, g.url+path, bytes.NewBufferString(body))
	if err != nil {
		g.t.Fatal(err)
	}
	request.Header.Set("Authorization", "Bearer "+testToken)
	request.Header.Set("X-Omi-Service-Caller", "backend")
	request.Header.Set("X-Omi-User-Uid", testUID)
	for i := 0; i+1 < len(headers); i += 2 {
		if headers[i+1] == "" {
			request.Header.Del(headers[i])
			continue
		}
		request.Header.Set(headers[i], headers[i+1])
	}
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		g.t.Fatal(err)
	}
	defer func() {
		if closeErr := response.Body.Close(); closeErr != nil {
			g.t.Error(closeErr)
		}
	}()
	raw, err := io.ReadAll(response.Body)
	if err != nil {
		g.t.Fatal(err)
	}
	return reply{status: response.StatusCode, header: response.Header, body: string(raw)}
}

// attempts returns the ledger documents of one request id, by ordinal.
func (g rig) attempts(requestID string) []map[string]any {
	g.t.Helper()
	docs, err := g.bench.Raw.Collection("llm_gateway_attempts").Where("request_id", "==", requestID).Documents(context.Background()).GetAll()
	if err != nil {
		g.t.Fatal(err)
	}
	out := make([]map[string]any, len(docs))
	for _, doc := range docs {
		data := doc.Data()
		ordinal := int(doc.Ref.ID[len(doc.Ref.ID)-1] - '1')
		if ordinal < 0 || ordinal >= len(out) {
			g.t.Fatalf("unexpected attempt id %s", doc.Ref.ID)
		}
		out[ordinal] = data
	}
	return out
}

func (g rig) ledgerSize() int {
	g.t.Helper()
	docs, err := g.bench.Raw.Collection("llm_gateway_attempts").Documents(context.Background()).GetAll()
	if err != nil {
		g.t.Fatal(err)
	}
	return len(docs)
}

func chatBody(t *testing.T, content string) string {
	t.Helper()
	raw, err := rules.Encode(rules.Value{Kind: rules.KindObject, Obj: []rules.Member{
		{Key: "model", Val: rules.String(testLane)},
		{Key: "messages", Val: rules.Value{Kind: rules.KindArray, Arr: []rules.Value{{Kind: rules.KindObject, Obj: []rules.Member{
			{Key: "role", Val: rules.String("user")}, {Key: "content", Val: rules.String(content)},
		}}}}},
	}}, rules.Format{})
	if err != nil {
		t.Fatal(err)
	}
	return string(raw)
}
