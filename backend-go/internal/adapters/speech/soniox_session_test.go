package speech

import (
	"context"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"sync"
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
	staging := &memoryStaging{}
	transport := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
	a := queuetest.Admitting(t, "owner")
	if _, err := transport.SendReserved(t.Context(), a, Request{Audio: []byte("fixture")}); err == nil {
		t.Fatal("accepted an incomplete paid response")
	}
	if got := paid.Load(); got != 1 {
		t.Fatalf("paid submissions: %d", got)
	}
	if held := staging.held(); len(held) != 0 {
		t.Fatalf("a confirmed DELETE must forget the file: %v", held)
	}
}

// memoryStaging stands in for the Postgres ledger, which
// TestSonioxStagingWaitsForItsPassThenRetriesUntilForgotten covers.
type memoryStaging struct {
	mu        sync.Mutex
	paths     map[string]bool
	recordErr func(path string) error
}

func (m *memoryStaging) RecordSonioxStaging(_ context.Context, path string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.recordErr != nil {
		if err := m.recordErr(path); err != nil {
			return err
		}
	}
	if m.paths == nil {
		m.paths = map[string]bool{}
	}
	m.paths[path] = true
	return nil
}

func (m *memoryStaging) ForgetSonioxStaging(_ context.Context, path string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	delete(m.paths, path)
	return nil
}

func (m *memoryStaging) DueSonioxStaging(context.Context, int) ([]string, error) {
	return m.held(), nil
}

func (m *memoryStaging) held() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	return slices.Sorted(maps.Keys(m.paths))
}

const (
	stagedFile          = "/files/6d644ac2-4406-4c0c-9216-f42c460f3138"
	stagedTranscription = "/transcriptions/0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11"
)

func stagingVendor(t *testing.T, deletes *atomic.Int32, failDeletes *atomic.Bool) *httptest.Server {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		var body string
		switch r.Method + " " + r.URL.Path {
		case "POST /files":
			body = `{"id":"6d644ac2-4406-4c0c-9216-f42c460f3138"}`
		case "POST /transcriptions":
			body = `{"id":"0b8a1c1e-58c7-4d65-9d44-8f1b0f0e6d11","status":"completed"}`
		case "GET " + stagedTranscription + "/transcript":
			body = `{"text":"hi","tokens":[{"text":"hi","start_ms":0,"end_ms":500,"speaker":"1","is_final":true}]}`
		case "DELETE " + stagedFile, "DELETE " + stagedTranscription:
			deletes.Add(1)
			if failDeletes != nil && failDeletes.Load() {
				w.WriteHeader(http.StatusServiceUnavailable)
				return
			}
			w.WriteHeader(http.StatusNoContent)
			return
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if _, err := w.Write([]byte(body)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	return server
}

// TestSonioxStagingIsDurableBeforeCleanup refuses to send without a durable
// record of each remote path, and removes whatever it could not record.
func TestSonioxStagingIsDurableBeforeCleanup(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	in := Request{Audio: []byte("fixture")}
	lost := errors.New("database unavailable")
	for name, tc := range map[string]struct {
		fail    string
		paid    bool
		deletes int32
	}{
		"file record lost":          {fail: stagedFile, paid: false, deletes: 1},
		"transcription record lost": {fail: stagedTranscription, paid: true, deletes: 2},
	} {
		t.Run(name, func(t *testing.T) {
			var deletes atomic.Int32
			server := stagingVendor(t, &deletes, nil)
			staging := &memoryStaging{recordErr: func(path string) error {
				if path == tc.fail {
					return lost
				}
				return nil
			}}
			soniox := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
			_, err := soniox.SendReserved(t.Context(), a, in)
			if err == nil || ReservedSendMayBePaid(err) != tc.paid {
				t.Fatalf("send = %v, paid %t", err, ReservedSendMayBePaid(err))
			}
			if deletes.Load() != tc.deletes || len(staging.held()) != 0 {
				t.Fatalf("deletes %d, still held %v", deletes.Load(), staging.held())
			}
		})
	}
	if _, err := (&ReservedSoniox{origin: "http://127.0.0.1:1", key: "synthetic", clock: clock.Fixed{}}).SendReserved(t.Context(), a, in); err == nil || ReservedSendMayBePaid(err) {
		t.Fatalf("sent without a staging ledger: %v", err)
	}
}

// TestSonioxSweepRemovesStrandedCopies covers a pass that never released:
// the sweep retries until Soniox confirms each DELETE.
func TestSonioxSweepRemovesStrandedCopies(t *testing.T) {
	var deletes atomic.Int32
	var failDeletes atomic.Bool
	server := stagingVendor(t, &deletes, &failDeletes)
	staging := &memoryStaging{}
	soniox := &ReservedSoniox{origin: server.URL, key: "synthetic", http: server.Client(), clock: clock.Fixed{}, staging: staging}
	got, err := soniox.SendReserved(t.Context(), queuetest.Admitting(t, "owner"), Request{Audio: []byte("fixture")})
	if err != nil || got.Release == nil {
		t.Fatalf("send: %v", err)
	}
	// The worker dies before Release. Soniox is briefly unavailable.
	failDeletes.Store(true)
	if err := soniox.SweepStaging(t.Context()); err == nil || len(staging.held()) != 2 {
		t.Fatalf("forgot a copy Soniox did not delete: %v %v", err, staging.held())
	}
	failDeletes.Store(false)
	if err := soniox.SweepStaging(t.Context()); err != nil || len(staging.held()) != 0 || deletes.Load() != 4 {
		t.Fatalf("sweep: %v, held %v, deletes %d", err, staging.held(), deletes.Load())
	}
}
