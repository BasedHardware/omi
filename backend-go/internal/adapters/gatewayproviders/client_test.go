package gatewayproviders

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/gatewayproviders/providertest"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func dial(t *testing.T, fake *providertest.Fake, key string, maxBytes int64) *Client {
	t.Helper()
	client, err := New(Config{MaxResponseBytes: maxBytes, Endpoints: map[string]Endpoint{
		"openai": {BaseURL: fake.URL + "/v1/", APIKey: key, Headers: map[string]string{"X-Test-Route": "synthetic"}},
	}}, &http.Client{})
	if err != nil {
		t.Fatal(err)
	}
	return client
}

func step(t *testing.T) gateway.Step {
	t.Helper()
	request, err := rules.ParseJSON([]byte(`{"model":"provider-model","messages":[{"role":"user","content":"héllo <b>"}]}`))
	if err != nil {
		t.Fatal(err)
	}
	return gateway.Step{Ref: gateway.ProviderRef{Provider: "openai", Model: "provider-model"}, Request: request}
}

func call(t *testing.T) apix.Call {
	t.Helper()
	return apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthSignedToken, Tenant: "uid-test-1"}})
}

func TestASuccessfulCallSendsTheRequestOnceWithTheDeploymentKey(t *testing.T) {
	t.Parallel()
	fake := providertest.Start(t, providertest.Reply{Status: 200, Body: providertest.ChatCompletion})
	client := dial(t, fake, "test-provider-key", 0)
	got, fault := client.Chat(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), time.Minute)
	if fault != nil || !rules.ChatShapeOK(got) {
		t.Fatalf("chat: %+v %+v", got, fault)
	}
	calls := fake.Calls()
	if len(calls) != 1 || calls[0].Path != "/v1/chat/completions" || calls[0].Authorization != "Bearer test-provider-key" ||
		calls[0].Body != `{"model":"provider-model","messages":[{"role":"user","content":"héllo <b>"}]}` {
		t.Fatalf("the request must arrive once, unescaped and in order: %+v", calls)
	}
	if !client.Known("openai") || client.Known("anthropic") {
		t.Fatal("only configured providers are known")
	}
	if _, fault := client.Embed(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), time.Minute); fault != nil || fake.Calls()[1].Path != "/v1/embeddings" {
		t.Fatalf("embed: %+v %+v", fault, fake.Calls())
	}
}

func TestAProviderErrorBecomesAClassAndItsTextIsDropped(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name  string
		reply providertest.Reply
		byok  bool
		want  rules.FailureClass
	}{
		{"a managed 429", providertest.Reply{Status: 429, Body: `{"error":{"message":"PROVIDER-TEXT"}}`, Header: map[string]string{"Retry-After": "3"}}, false, rules.Provider429OmiPaid},
		{"a managed 500", providertest.Reply{Status: 500, Body: strings.Repeat("x", 5000)}, false, rules.Provider5xxOmiPaid},
		{"a caller's key refused", providertest.Reply{Status: 401, Body: `{}`}, true, rules.BYOKAuth},
		{"a 200 that is not JSON", providertest.Reply{Status: 200, Body: `<html>`}, false, rules.Provider5xxOmiPaid},
		{"a 200 that is not an object", providertest.Reply{Status: 200, Body: `[1]`}, false, rules.Provider5xxOmiPaid},
		{"a redirect, which is never followed", providertest.Reply{Status: 302, Header: map[string]string{"Location": "http://127.0.0.1:1/"}, Body: `{}`}, false, rules.Provider5xxOmiPaid},
	}
	for _, tc := range cases {
		fake := providertest.Start(t, tc.reply)
		cred := gateway.ForwardedCredentials(nil)
		if tc.byok {
			cred = gateway.ForwardedCredentials(map[string]string{"openai": "byok-test-key"})
		}
		_, fault := dial(t, fake, "test-provider-key", 0).Chat(t.Context(), call(t), step(t), cred, time.Minute)
		if fault == nil || fault.Class != tc.want {
			t.Errorf("%s: %+v", tc.name, fault)
			continue
		}
		if tc.reply.Status == 429 && (!fault.HasRetryAfter || fault.RetryAfterSeconds != 3) {
			t.Errorf("%s: Retry-After lost: %+v", tc.name, fault)
		}
		if tc.byok && fake.Calls()[0].Authorization != "Bearer byok-test-key" {
			t.Errorf("%s: the forwarded key was not the key sent", tc.name)
		}
		if len(fake.Calls()) != 1 {
			t.Errorf("%s: %d calls for one attempt", tc.name, len(fake.Calls()))
		}
	}
}

func TestACallWithNoUsableKeyOrPastItsBoundsNeverSpends(t *testing.T) {
	t.Parallel()
	fake := providertest.Start(t, providertest.Reply{Status: 200, Body: providertest.ChatCompletion})
	if _, fault := dial(t, fake, "", 0).Chat(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), time.Minute); fault == nil || fault.Class != rules.InvalidConfig {
		t.Fatalf("no deployment key: %+v", fault)
	}
	byokElsewhere := gateway.ForwardedCredentials(map[string]string{"anthropic": "byok-test-key"})
	if _, fault := dial(t, fake, "test-provider-key", 0).Chat(t.Context(), call(t), step(t), byokElsewhere, time.Minute); fault == nil || fault.Class != rules.MissingBYOKKey {
		t.Fatalf("a BYOK request must not spend the deployment key: %+v", fault)
	}
	other := step(t)
	other.Ref.Provider = "unwired"
	if _, fault := dial(t, fake, "test-provider-key", 0).Chat(t.Context(), call(t), other, gateway.ForwardedCredentials(nil), time.Minute); fault == nil || fault.Class != rules.InvalidConfig {
		t.Fatalf("an unwired provider: %+v", fault)
	}
	if len(fake.Calls()) != 0 {
		t.Fatalf("a call with no usable key reached the provider: %+v", fake.Calls())
	}
	if _, fault := dial(t, fake, "test-provider-key", 16).Chat(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), time.Minute); fault == nil || fault.Class != rules.Provider5xxOmiPaid {
		t.Fatalf("a response over the size bound: %+v", fault)
	}
	slow := providertest.Start(t, providertest.Reply{Status: 200, Body: providertest.ChatCompletion, Delay: 5 * time.Second})
	if _, fault := dial(t, slow, "test-provider-key", 0).Chat(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), 50*time.Millisecond); fault == nil || fault.Class != rules.TimeoutBeforeOutput {
		t.Fatalf("an attempt past its deadline: %+v", fault)
	}
	for _, base := range []string{"ftp://example.test", "https://user@example.test", "https://example.test?x=1", "://bad"} {
		if _, err := New(Config{Endpoints: map[string]Endpoint{"openai": {BaseURL: base}}}, &http.Client{}); err == nil {
			t.Errorf("base URL %q was accepted", base)
		}
	}
	if _, err := New(Config{}, nil); err == nil {
		t.Error("a nil HTTP client was accepted")
	}
}

type closeFailure struct {
	*strings.Reader
	closed bool
}

func (b *closeFailure) Close() error { b.closed = true; return http.ErrBodyReadAfterClose }
func (b *closeFailure) RoundTrip(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Body: b}, nil
}

func TestCleanupErrorCannotRetryAPaidCompletion(t *testing.T) {
	body := &closeFailure{Reader: strings.NewReader(providertest.ChatCompletion)}
	cfg := Config{Endpoints: map[string]Endpoint{"openai": {BaseURL: "https://example.com", APIKey: "test"}}}
	var failures int
	cfg.OnCloseError = func() { failures++ }
	client, err := New(cfg, &http.Client{Transport: body})
	if err != nil {
		t.Fatal(err)
	}
	value, fault := client.Chat(t.Context(), call(t), step(t), gateway.ForwardedCredentials(nil), time.Minute)
	if fault != nil || !body.closed || failures != 1 || !rules.ChatShapeOK(value) {
		t.Fatalf("closed=%t fault=%v", body.closed, fault)
	}
	for _, limit := range []int64{-1, 1<<63 - 1} {
		cfg.MaxResponseBytes = limit
		if _, err = New(cfg, &http.Client{}); err == nil {
			t.Errorf("accepted limit %d", limit)
		}
	}
}

func TestTransportTimeoutBeforeAttemptDeadline(t *testing.T) {
	if got := transportFault(t.Context(), context.DeadlineExceeded); got.Class != rules.TimeoutBeforeOutput {
		t.Fatalf("timeout mapped to %v", got.Class)
	}
}

func TestStreamRequiresCompleteFirstEventAndClosesOnce(t *testing.T) {
	for _, data := range []string{"", ": heartbeat\n", "data: " + strings.Repeat("x", 1<<20) + "\n\n", "data: first\r\ndata: second\r\n\r\n"} {
		body := &closeFailure{Reader: strings.NewReader(data)}
		closed := 0
		client, err := New(Config{Endpoints: map[string]Endpoint{"openai": {BaseURL: "http://127.0.0.1:1", APIKey: "test"}}, OnCloseError: func() { closed++ }}, &http.Client{Transport: body})
		if err != nil {
			t.Fatal(err)
		}
		stream, fault := client.OpenChat(t.Context(), call(t), step(t), gateway.Credentials{}, time.Minute)
		if strings.HasPrefix(data, "data: first") {
			if fault != nil || body.closed {
				t.Fatalf("open: %v", fault)
			}
			first, readErr := stream.Next()
			stream.Close()
			if readErr != nil || first != "first\nsecond" {
				t.Fatalf("event %q %v", first, readErr)
			}
		} else if fault == nil || stream != nil {
			t.Fatal("committed invalid stream")
		}
		if !body.closed || closed != 1 {
			t.Fatalf("close count %d", closed)
		}
	}
}

type streamTransport struct {
	ctx  context.Context
	body io.ReadCloser
}

func (s *streamTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	s.ctx = req.Context()
	return &http.Response{StatusCode: http.StatusOK, Body: s.body}, nil
}

func TestStreamBudgetEndsAfterFirstEvent(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		reader, writer := io.Pipe()
		tr := &streamTransport{body: reader}
		client, err := New(Config{Endpoints: map[string]Endpoint{"openai": {BaseURL: "http://127.0.0.1:1", APIKey: "test"}}}, &http.Client{Transport: tr})
		if err != nil {
			t.Fatal(err)
		}
		go func() {
			defer func() {
				if err := writer.Close(); err != nil {
					t.Error(err)
				}
			}()
			if _, err := io.WriteString(writer, "data: first\n\n"); err != nil {
				return
			}
			time.Sleep(121 * time.Second)
			if tr.ctx.Err() == nil {
				if _, err := io.WriteString(writer, "data: [DONE]\n\n"); err != nil {
					t.Error(err)
				}
			}
		}()
		stream, fault := client.OpenChat(ctx, call(t), step(t), gateway.Credentials{}, 120*time.Second)
		if fault != nil {
			t.Fatal(fault)
		}
		defer stream.Close()
		for _, want := range []string{"first", "[DONE]"} {
			if got, err := stream.Next(); err != nil || got != want {
				t.Fatalf("event %q, %v", got, err)
			}
		}
		cancel()
		if tr.ctx.Err() == nil {
			t.Fatal("lost downstream cancellation")
		}
	})
}

func TestStreamFlushesFinalEventAtEOF(t *testing.T) {
	for _, data := range []string{"[DONE]", "one\ndata: two\n"} {
		fake := providertest.Start(t, providertest.Reply{Status: 200, Body: "data: first\n\ndata: " + data})
		stream, fault := dial(t, fake, "test", 0).OpenChat(t.Context(), call(t), step(t), gateway.Credentials{}, time.Minute)
		if fault != nil {
			t.Fatal(fault)
		}
		for _, want := range []string{"first", strings.TrimSuffix(strings.ReplaceAll(data, "data: ", ""), "\n")} {
			if got, err := stream.Next(); err != nil || got != want {
				t.Fatalf("event %q, %v", got, err)
			}
		}
		if _, err := stream.Next(); !errors.Is(err, io.ErrUnexpectedEOF) {
			t.Fatalf("empty EOF: %v", err)
		}
		stream.Close()
	}
}
