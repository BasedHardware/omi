package speech

import (
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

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
