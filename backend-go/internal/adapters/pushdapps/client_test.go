package pushdapps

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"golang.org/x/oauth2"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type roundTripFunc func(*http.Request) (*http.Response, error)

func (f roundTripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestTranscriptForwardsJSONWithDedicatedBearerAndAcceptsDuplicate(t *testing.T) {
	t.Parallel()
	var authorization string
	var body string
	client := newWithTransport(
		"https://backend-sync.example/internal/pushd/realtime-integrations",
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "dedicated-oidc"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			authorization = r.Header.Get("Authorization")
			payload, err := io.ReadAll(r.Body)
			if err != nil {
				return nil, err
			}
			body = string(payload)
			return &http.Response{
				StatusCode: http.StatusAccepted,
				Body:       io.NopCloser(strings.NewReader(`{"outcome":"duplicate"}`)),
				Header:     make(http.Header),
				Request:    r,
			}, nil
		}),
	)
	err := client.Transcript(t.Context(), "uid-1", "ios", pushd.TranscriptItem{
		RequestID: "session-1:1", MemoryID: "conversation-1",
		Segments: []json.RawMessage{json.RawMessage(`{"text":"hello"}`)},
	})
	if err != nil {
		t.Fatal(err)
	}
	if authorization != "Bearer dedicated-oidc" {
		t.Fatalf("authorization = %q", authorization)
	}
	for _, fragment := range []string{`"uid":"uid-1"`, `"client_kind":"ios"`, `"conversation_id":"conversation-1"`, `"request_id":"session-1:1"`} {
		if !strings.Contains(body, fragment) {
			t.Errorf("request body %q lacks %q", body, fragment)
		}
	}
}

func TestTranscriptUnknownOutcomeIsNotRetried(t *testing.T) {
	t.Parallel()
	calls := 0
	client := newWithTransport(
		"https://backend-sync.example/internal/pushd/realtime-integrations",
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "token"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			calls++
			return &http.Response{StatusCode: http.StatusGatewayTimeout, Body: io.NopCloser(strings.NewReader("")), Header: make(http.Header), Request: r}, nil
		}),
	)
	err := client.Transcript(t.Context(), "uid-1", "ios", pushd.TranscriptItem{RequestID: "session-1:2"})
	if err == nil || calls != 1 {
		t.Fatalf("timeout err=%v calls=%d, want one unknown attempt and no retry", err, calls)
	}
}

func TestTranscriptEncodesMissingSegmentsAsAnEmptyList(t *testing.T) {
	t.Parallel()
	var body string
	client := newWithTransport(
		"https://backend-sync.example/internal/pushd/realtime-integrations",
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "token"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			payload, err := io.ReadAll(r.Body)
			if err != nil {
				return nil, err
			}
			body = string(payload)
			return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader(`{"outcome":"accepted"}`)), Header: make(http.Header), Request: r}, nil
		}),
	)
	if err := client.Transcript(t.Context(), "uid-1", "ios", pushd.TranscriptItem{RequestID: "session-1:3"}); err != nil {
		t.Fatal(err)
	}
	var payload map[string]json.RawMessage
	if err := json.Unmarshal([]byte(body), &payload); err != nil {
		t.Fatal(err)
	}
	if string(payload["segments"]) != "[]" {
		t.Fatalf("segments = %s, want []", payload["segments"])
	}
}

func TestTranscriptRequestBounds(t *testing.T) {
	t.Parallel()
	calls := 0
	client := newWithTransport(
		"https://backend-sync.example/internal/pushd/realtime-integrations",
		oauth2.StaticTokenSource(&oauth2.Token{AccessToken: "token"}), time.Second,
		roundTripFunc(func(r *http.Request) (*http.Response, error) {
			calls++
			return &http.Response{StatusCode: http.StatusAccepted, Body: io.NopCloser(strings.NewReader(`{"outcome":"accepted"}`)), Header: make(http.Header), Request: r}, nil
		}),
	)
	if err := client.Transcript(t.Context(), "uid-1", "ios", pushd.TranscriptItem{}); err == nil || calls != 0 {
		t.Fatalf("missing request ID err=%v calls=%d, want rejection before send", err, calls)
	}
	item := pushd.TranscriptItem{RequestID: "request", Segments: make([]json.RawMessage, 257)}
	if err := client.Transcript(t.Context(), "uid-1", "ios", item); err == nil || calls != 0 {
		t.Fatalf("oversized batch err=%v calls=%d, want rejection before send", err, calls)
	}
	item.Segments = item.Segments[:256]
	for i := range item.Segments {
		item.Segments[i] = json.RawMessage("{}")
	}
	if err := client.Transcript(t.Context(), "uid-1", "ios", item); err != nil || calls != 1 {
		t.Fatalf("full batch err=%v calls=%d, want one accepted request", err, calls)
	}
}

func TestNewRejectsNonHTTPSOrWrongRouteBeforeCredentials(t *testing.T) {
	t.Parallel()
	for _, target := range []string{
		"http://backend-sync.example/internal/pushd/realtime-integrations",
		"https://backend-sync.example/other",
		"https://backend-sync.example/internal/pushd/realtime-integrations?debug=1",
	} {
		if _, err := New(context.Background(), Config{URL: target, Audience: "audience"}); err == nil {
			t.Errorf("accepted endpoint %q", target)
		}
	}
}
