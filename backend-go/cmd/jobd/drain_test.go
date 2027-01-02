package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/kitstore"
	wire "github.com/BasedHardware/omi/backend-go/internal/conformance/stubapi"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// A shutdown signal arrives while a handler waits for speech. The handler's call is not
// cancelled: it gets its reply and the job succeeds before serve returns.
func TestShutdownLetsARunningHandlerFinish(t *testing.T) {
	t.Parallel()
	entered, release := make(chan struct{}), make(chan struct{})
	aborted := make(chan struct{}, 1)
	stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/accounts/owner":
			if err := json.NewEncoder(w).Encode(wire.Account{}); err != nil {
				t.Error(err)
			}
		case "/speech/unit":
			var body json.RawMessage
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
				t.Error(err)
			}
			close(entered)
			select {
			case <-r.Context().Done():
				aborted <- struct{}{}
			case <-release:
				if _, err := w.Write([]byte(`{"result":"transcribed"}`)); err != nil {
					t.Error(err)
				}
			}
		default:
			http.NotFound(w, r)
		}
	}))
	t.Cleanup(stub.Close)
	h := queuetest.Open(t, queuetest.Policy(), kinds()...)
	kit, err := kitstore.Open(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(kit.Close)
	if err = kit.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	m := &metrics{counters: make(map[string]uint64), histograms: make(map[string]histogram)}
	client, err := wire.New(stub.URL, 1, m, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	units := &batchunit.Service{Queue: h.Store, Accounts: wire.BatchAccounts{Client: client}, Keys: wire.BatchKey, Observer: wire.BatchObserver{Client: client}}
	server := &api{store: h.Store, kit: kit, units: units}
	response := httptest.NewRecorder()
	server.routes().ServeHTTP(response, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/batch/owner/units",
		strings.NewReader(`{"unit_id":"unit","input":"audio","order_at":"2026-01-01T00:00:00Z"}`)))
	if response.Code != http.StatusAccepted {
		t.Fatalf("admission returned HTTP %d, %s", response.Code, response.Body)
	}

	cfg := config{Config: queuetest.Policy(), port: "0", stub: stub.URL, secret: "synthetic test secret to encrypt replies"}
	ctx, signal := context.WithCancel(t.Context())
	defer signal()
	ended := make(chan error, 1)
	go func() { ended <- serve(ctx, cfg, h.Store, kit, m) }()
	select {
	case <-entered:
	case serveErr := <-ended:
		t.Fatalf("serve ended early: %v", serveErr)
	case <-time.After(10 * time.Second):
		t.Fatal("the handler did not start")
	}
	signal()
	select {
	case <-aborted:
		t.Fatal("the signal cancelled a running handler")
	case serveErr := <-ended:
		t.Fatalf("serve did not wait for the handler: %v", serveErr)
	case <-time.After(200 * time.Millisecond):
	}
	close(release)
	if serveErr := <-ended; serveErr != nil {
		t.Fatal(serveErr)
	}
	job, err := h.Store.Get(t.Context(), wire.BatchKey("owner", "unit"))
	if err != nil || job.Outcome == nil || *job.Outcome != queue.TerminalSuccess {
		t.Fatalf("interrupted job = %+v, %v", job, err)
	}
}
