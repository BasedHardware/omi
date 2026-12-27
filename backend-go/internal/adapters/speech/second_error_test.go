package speech

import (
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestReservedSendError(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	for _, status := range []int{400, 402, 408, 413, 418, 422, 429, 500, 503} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(status) }))
		m := NewReservedModulate("synthetic", nil)
		m.endpoint, m.http = server.URL, server.Client()
		_, err := m.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")})
		server.Close()
		for _, failure := range []error{err, refusedCall(http.MethodPost, "/transcriptions", status, nil)} {
			if ReservedSendError(failure) != (status == 429 || status >= 500) {
				t.Fatalf("status %d: %v", status, failure)
			}
		}
	}
}

func TestSecondErrorSonioxDoesNotRetry429(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		if calls.Add(1) == 1 {
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		w.WriteHeader(http.StatusBadRequest)
	}))
	defer server.Close()
	client := &ReservedSoniox{origin: server.URL, http: server.Client(), clock: &sonioxPollClock{}, staging: &memoryStaging{}}
	err := client.createTranscription(t.Context(), queuetest.Admitting(t, "owner"), Request{FinalTry: true}, nil, &sonioxState{})
	if !ReservedSendError(err) || calls.Load() != 1 {
		t.Fatalf("%d creates: %v", calls.Load(), err)
	}
}
