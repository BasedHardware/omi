package chatstream

import (
	"bytes"
	"context"
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func desktopRequest(t *testing.T, body string, headers http.Header) (*httptest.ResponseRecorder, *DesktopRequest) {
	t.Helper()
	var got *DesktopRequest
	p := ports(func(_ context.Context, _ apix.Call, turn Turn, _ func(Delta) error) (Completion, error) {
		got = turn.Desktop
		return Completion{}, nil
	})
	u, err := Unit(p)
	if err != nil {
		t.Fatal(err)
	}
	h := apitest.Open(t, u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/chat/completions", strings.NewReader(body))
	req.Header.Set("Authorization", apitest.Bearer("chat-stream-test-user"))
	req.Header.Set("Content-Type", "application/json")
	for k, values := range headers {
		for _, v := range values {
			req.Header.Add(k, v)
		}
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	return w, got
}

func TestDesktopParameters(t *testing.T) {
	const body = `{"stream":true,"model":"demo","messages":[{"role":"user","content":"hi"}],
 "frequency_penalty":0,"logit_bias":{"5":2},"logprobs":false,"max_completion_tokens":320,
 "metadata":{"key":"value"},"n":1,"presence_penalty":0.5,"prompt_cache_key":"k",
 "prompt_cache_options":{"enabled":true},"response_format":{"type":"json_object"},"seed":42,
 "service_tier":"auto","stop":["end"],"stream_options":{"include_usage":true},"top_logprobs":2,
 "top_p":0.9,"user":"u","tools":[],"tool_choice":"none","max_tokens":100,"temperature":0}`
	w, d := desktopRequest(t, strings.TrimSuffix(body, "}")+`,"unknown":true}`, nil)
	data, err := json.Marshal(d)
	if err != nil {
		t.Fatal(err)
	}
	var got, want map[string]json.RawMessage
	if json.Unmarshal(data, &got) != nil || json.Unmarshal([]byte(body), &want) != nil || !maps.EqualFunc(got, want, func(a, b json.RawMessage) bool { return bytes.Equal(a, b) }) {
		t.Fatalf("status %d gateway got %s", w.Code, data)
	}
}

func TestDesktopBodyLimit(t *testing.T) {
	const prefix = `{"model":"demo","stream":true,"messages":[{"role":"user","content":"`
	const suffix = `"}]}`
	body := prefix + strings.Repeat("a", (16<<20)-len(prefix)-len(suffix)) + suffix
	if w, d := desktopRequest(t, body, nil); w.Code != 200 || d == nil {
		t.Fatalf("at limit: %d", w.Code)
	}
	if w, d := desktopRequest(t, body+" ", nil); w.Code != 413 || d != nil {
		t.Fatalf("over limit: %d", w.Code)
	}
}

func TestDesktopDefaultModel(t *testing.T) {
	for _, model := range []string{"", `"model":"",`, `"model":"  ",`} {
		w, d := desktopRequest(t, "{"+model+`"stream":true,"messages":[{}]}`, nil)
		if w.Code != 200 || d == nil || d.Model != "omi:auto:chat-agent" {
			t.Fatalf("%s: %d %+v", model, w.Code, d)
		}
	}
}

func TestDesktopNullModel(t *testing.T) {
	w, d := desktopRequest(t, `{"model":null,"stream":true,"messages":[{}]}`, nil)
	if w.Code != 422 || d != nil {
		t.Fatalf("null model: %d", w.Code)
	}
}

func TestDesktopContract(t *testing.T) {
	const body = `{"stream":true,"model":"demo","messages":[{}]}`
	const version = "X-Omi-Chat-Contract-Version"
	for _, tc := range []struct {
		headers http.Header
		id      string
	}{
		{nil, "reply"}, {http.Header{version: {"1"}, "X-Omi-Request-Id": {"client-id"}}, "client-id"},
	} {
		w, d := desktopRequest(t, body, tc.headers)
		if w.Code != 200 || d == nil || w.Header().Get(version) != "1" || w.Header().Get("X-Request-Id") != tc.id {
			t.Fatalf("%d %v", w.Code, w.Header())
		}
	}
	for _, v := range []string{"2", ""} {
		w, d := desktopRequest(t, body, http.Header{version: {v}})
		if w.Code != 426 || d != nil || !strings.Contains(w.Body.String(), "Unsupported chat contract version") {
			t.Fatalf("%d %s", w.Code, w.Body.String())
		}
	}
}
