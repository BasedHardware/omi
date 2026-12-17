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
