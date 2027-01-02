package main

import (
	"context"
	"encoding/json"
	"net"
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
	h, kit, m, cfg := openServe(t, stub.URL)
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

// openServe opens what serve needs: a migrated database and the configuration for stub.
func openServe(t *testing.T, stub string) (*queuetest.Harness, *kitstore.Store, *metrics, config) {
	t.Helper()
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
	return h, kit, m, config{Config: queuetest.Policy(), port: "0", stub: stub, secret: "synthetic test secret to encrypt replies"}
}

// A shutdown signal arrives while an HTTP request waits for the account source. The
// request keeps its context and gets its answer before serve returns.
func TestShutdownLetsAnOpenRequestFinish(t *testing.T) {
	t.Parallel()
	entered, release := make(chan struct{}), make(chan struct{})
	aborted := make(chan struct{}, 1)
	stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		close(entered)
		select {
		case <-r.Context().Done():
			aborted <- struct{}{}
		case <-release:
			if err := json.NewEncoder(w).Encode(wire.Account{EntitlementGeneration: 1}); err != nil {
				t.Error(err)
			}
		}
	}))
	t.Cleanup(stub.Close)
	h, kit, m, cfg := openServe(t, stub.URL)
	var listen net.ListenConfig
	reserved, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	address := reserved.Addr().String()
	if _, cfg.port, err = net.SplitHostPort(address); err != nil {
		t.Fatal(err)
	}
	if err = reserved.Close(); err != nil {
		t.Fatal(err)
	}
	ctx, signal := context.WithCancel(t.Context())
	defer signal()
	ended := make(chan error, 1)
	go func() { ended <- serve(ctx, cfg, h.Store, kit, m) }()
	waitListening(t, address)

	status := make(chan int, 1)
	go func() {
		request, requestErr := http.NewRequestWithContext(t.Context(), http.MethodPost, "http://"+address+"/v1/batch/owner/entitlement-changed", nil)
		if requestErr != nil {
			t.Error(requestErr)
			return
		}
		response, doErr := (&http.Client{Timeout: 20 * time.Second}).Do(request)
		if doErr != nil {
			t.Error(doErr)
			status <- 0
			return
		}
		if closeErr := response.Body.Close(); closeErr != nil {
			t.Error(closeErr)
		}
		status <- response.StatusCode
	}()
	select {
	case <-entered:
	case <-time.After(10 * time.Second):
		t.Fatal("the request did not reach the account source")
	}
	signal()
	select {
	case <-aborted:
		t.Fatal("the signal cancelled an open request")
	case serveErr := <-ended:
		t.Fatalf("serve did not wait for the request: %v", serveErr)
	case <-time.After(200 * time.Millisecond):
	}
	close(release)
	if got := <-status; got != http.StatusNoContent {
		t.Fatalf("open request returned HTTP %d", got)
	}
	if serveErr := <-ended; serveErr != nil {
		t.Fatal(serveErr)
	}
}

func waitListening(t *testing.T, address string) {
	t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for {
		conn, err := (&net.Dialer{}).DialContext(t.Context(), "tcp", address)
		if err == nil {
			if err = conn.Close(); err != nil {
				t.Fatal(err)
			}
			return
		}
		if time.Now().After(deadline) {
			t.Fatalf("serve did not listen: %v", err)
		}
		time.Sleep(5 * time.Millisecond)
	}
}
