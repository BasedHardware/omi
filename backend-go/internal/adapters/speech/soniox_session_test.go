package speech

import (
	"net/http"
	"net/http/httptest"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestReservedSonioxDoesNotResubmitAfterLostPaidReply(t *testing.T) {
	var paid atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			w.Header().Set("Content-Type", "application/json")
			if _, err := w.Write([]byte(`{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`)); err != nil {
				t.Error(err)
			}
		case "POST /transcriptions":
			paid.Add(1)
			// The upstream accepted the request but did not return its ID.
			w.Header().Set("Content-Length", "1000")
			w.WriteHeader(http.StatusOK)
			if _, err := w.Write([]byte("{")); err != nil {
				t.Error(err)
			}
		case "DELETE /files/6d644ac2-4406-4c0c-9216-f42c460f3138":
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}}
	a := queuetest.Admitting(t, "owner")
	if _, err := transport.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")}); err == nil {
		t.Fatal("accepted an incomplete paid response")
	}
	if got := paid.Load(); got != 1 {
		t.Fatalf("paid submissions: %d", got)
	}
}

type sonioxPollClock struct {
	clock.Fixed
	delays []time.Duration
}

func (c *sonioxPollClock) After(delay time.Duration) <-chan time.Time {
	c.delays = append(c.delays, delay)
	return c.Fixed.After(delay)
}

func TestReservedSonioxPollBackoff(t *testing.T) {
	var polls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reply := `{"status":"processing"}`
		switch r.URL.Path {
		case "/job":
			if polls.Add(1) >= 4 {
				reply = `{"status":"completed"}`
			}
		case "/job/transcript":
			reply = `{"text":"","tokens":[]}`
		default:
			t.Errorf("unexpected poll: %s", r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
			return
		}
		if _, err := w.Write([]byte(reply)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	clk := &sonioxPollClock{}
	client := &ReservedSoniox{origin: server.URL, http: server.Client(), clock: clk}
	if _, err := client.readTranscript(t.Context(), "/job", sonioxState{Status: "queued"}, "en"); err != nil {
		t.Fatal(err)
	}
	want := []time.Duration{500 * time.Millisecond, time.Second, 2 * time.Second, 2 * time.Second}
	if !slices.Equal(clk.delays, want) {
		t.Fatalf("polls after %v, want %v", clk.delays, want)
	}
}

func TestReservedSonioxRetriesRateLimitOnCreateAndPoll(t *testing.T) {
	var creates, polls, reads, limited atomic.Int32
	writeBody := func(w http.ResponseWriter, body string) {
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			writeBody(w, `{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`)
		case "POST /transcriptions":
			if creates.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"id":"8b0d327e-6d8d-4189-8077-156789123456","status":"queued"}`)
		case "GET /transcriptions/8b0d327e-6d8d-4189-8077-156789123456":
			if polls.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"status":"completed"}`)
		case "GET /transcriptions/8b0d327e-6d8d-4189-8077-156789123456/transcript":
			if reads.Add(1) == 1 {
				w.WriteHeader(http.StatusTooManyRequests)
				writeBody(w, `{"error":"rate_limited"}`)
				return
			}
			writeBody(w, `{"text":"hello","tokens":[{"text":"hello","start_ms":0,"end_ms":500,"speaker":1,"is_final":true}]}`)
		case "DELETE /transcriptions/8b0d327e-6d8d-4189-8077-156789123456", "DELETE /files/6d644ac2-4406-4c0c-9216-f42c460f3138":
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer server.Close()
	clk := &sonioxPollClock{}
	transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clk}
	transport.Observe429 = func() { limited.Add(1) }
	a := queuetest.Admitting(t, "owner")
	got, err := transport.SendReserved(t.Context(), a, Request{Audio: []byte("fixture"), Language: "en"})
	if limited.Load() != 3 {
		t.Fatalf("HTTP 429 count = %d, want 3", limited.Load())
	}
	if err != nil {
		t.Fatalf("SendReserved after 429s: %v", err)
	}
	if got.Release != nil {
		got.Release()
	}
	if len(got.Utterances) != 1 || got.Utterances[0].Text != "hello" {
		t.Fatalf("utterances: %+v", got.Utterances)
	}
	if creates.Load() != 2 || polls.Load() != 2 || reads.Load() != 2 {
		t.Fatalf("attempts create=%d poll=%d read=%d", creates.Load(), polls.Load(), reads.Load())
	}
}

func TestReservedModulateCountsOnlyHTTP429(t *testing.T) {
	var limited atomic.Int32
	a := queuetest.Admitting(t, "owner")
	for _, status := range []int{http.StatusPaymentRequired, http.StatusTooManyRequests} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
			w.WriteHeader(status)
		}))
		m := NewReservedModulate("synthetic")
		m.endpoint, m.http = server.URL, server.Client()
		m.Observe429 = func() { limited.Add(1) }
		_, err := m.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")})
		server.Close()
		if err == nil {
			t.Fatal("expected refusal")
		}
	}
	if limited.Load() != 1 {
		t.Fatalf("HTTP 429 count = %d, want 1", limited.Load())
	}
}
