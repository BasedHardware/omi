package syncjobs

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

func testHandler(t *testing.T, ports Consumers, standby bool) http.Handler {
	t.Helper()
	h, err := New(Config{MaxAttempts: 5, Concurrency: 1, Standby: standby}, func(_ context.Context, auth string) bool { return auth == "Bearer valid" }, ports)
	if err != nil {
		t.Fatal(err)
	}
	return h
}

func send(ctx context.Context, h http.Handler, body []byte, retries string) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(ctx, "POST", Path, bytes.NewReader(body))
	r.Header.Set("Authorization", "Bearer valid")
	r.Header.Set("X-CloudTasks-TaskRetryCount", retries)
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func TestDispatchFastAPI(t *testing.T) {
	raw, err := os.ReadFile("testdata/tasks.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Payload json.RawMessage `json:"payload"`
		Status  int             `json:"status"`
		Body    response        `json:"body"`
	}
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	var final, labels, enrich int
	h := testHandler(t, Consumers{
		FinalPass: func(_ context.Context, w Wake) (string, error) {
			final++
			if w.Key != strings.Repeat("a", 64) || w.Token != strings.Repeat("b", 32) {
				t.Error("wrong final pass wake")
			}
			return "stale", nil
		},
		Rerun: func(_ context.Context, l Labels) (string, error) {
			labels++
			if l.UID != "owner" || l.Conversation != "target" || l.Membership != strings.Repeat("c", 64) || l.QueuedAt != int64((labels-1)*42) {
				t.Error("wrong labels task")
			}
			return "skipped_off", nil
		},
		Reprocess: func(_ context.Context, w Wake) (Enrichment, error) {
			enrich++
			if w.Key != "key" || w.Token != "token" {
				t.Error("wrong enrichment wake")
			}
			return Enrichment{Status: "busy"}, nil
		},
	}, false)
	unbound, standby := testHandler(t, Consumers{}, false), testHandler(t, Consumers{}, true)
	for i, tc := range cases {
		w := send(t.Context(), h, tc.Payload, "0")
		var got response
		if json.Unmarshal(w.Body.Bytes(), &got) != nil || got != tc.Body || w.Code != tc.Status {
			t.Errorf("case %d: %d %s", i, w.Code, w.Body)
		}
		if tc.Body.Reason == "legacy_retired" {
			continue
		}
		if got := send(t.Context(), standby, tc.Payload, "0"); got.Code != 503 || !strings.Contains(got.Body.String(), "cutover_standby") {
			t.Fatalf("standby case %d: %d", i, got.Code)
		}
		if tc.Status == 200 {
			if got := send(t.Context(), unbound, tc.Payload, "4"); got.Code != 409 || !strings.Contains(got.Body.String(), "locked") {
				t.Fatalf("unbound case %d: %d", i, got.Code)
			}
		}
	}
	if final != 1 || labels != 2 || enrich != 1 {
		t.Fatal(final, labels, enrich)
	}
}

func TestLabelSlots(t *testing.T) {
	body := []byte(`{"kind":"speaker_label_rerun","uid":"u","conversation_id":"c","membership":"` + strings.Repeat("e", 64) + `"}`)
	started, release := make(chan struct{}, 1), make(chan struct{})
	h := testHandler(t, Consumers{Rerun: func(context.Context, Labels) (string, error) {
		started <- struct{}{}
		<-release
		return "", errors.New("unavailable")
	}}, false)
	done := make(chan int, 1)
	go func() { done <- send(t.Context(), h, body, "0").Code }()
	<-started
	for retries, want := range map[string]int{"0": 409, "3": 409, "bogus": 409, "4": 200} {
		w := send(t.Context(), h, body, retries)
		if w.Code != want || (want == 200) != strings.Contains(w.Body.String(), "dropped_busy") {
			t.Errorf("%s: %d %s", retries, w.Code, w.Body)
		}
	}
	close(release)
	if <-done != 500 || send(t.Context(), h, body, "1").Code != 500 {
		t.Fatal("failure consumed task or leaked slot")
	}
}

func TestDeliveryFailure(t *testing.T) {
	body := []byte(`{"kind":"sync_reprocess","key":"key","task_token":"token"}`)
	for _, result := range []Enrichment{{}, {Status: "retry"}, {Retry: true, Reason: "lease"}} {
		h := testHandler(t, Consumers{Reprocess: func(context.Context, Wake) (Enrichment, error) { return result, nil }}, false)
		if w := send(t.Context(), h, body, "0"); w.Code != 409 || result.Retry && !strings.Contains(w.Body.String(), "lease") {
			t.Fatal(w.Code, w.Body)
		}
	}
	h := testHandler(t, Consumers{}, false)
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if send(ctx, h, nil, "0").Code != 409 || send(t.Context(), h, make([]byte, 1<<20+1), "0").Code != 409 {
		t.Fatal("aborted or oversized delivery was acknowledged")
	}
}
