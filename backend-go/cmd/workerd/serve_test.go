package main

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestServeReturnsCleanlyAfterContextCancellation(t *testing.T) {
	t.Parallel()
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), testKind())
	workers := h.Start(nil)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	cfg := serveTestConfig(t)
	done := make(chan error, 1)
	started, stopped := make(chan struct{}), make(chan struct{})
	maintenance := func(ctx context.Context) {
		close(started)
		<-ctx.Done()
		close(stopped)
	}
	go func() {
		done <- serve(ctx, cfg, h.Store, workers, prometheus.NewRegistry(), maintenance, nil)
	}()

	waitForHealth(t, cfg.healthPort)
	select {
	case <-started:
	case <-time.After(time.Second):
		t.Fatal("maintenance did not start")
	}
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("serve after cancellation: %v", err)
		}
		select {
		case <-stopped:
		default:
			t.Fatal("serve returned before maintenance stopped")
		}
	case <-time.After(3 * time.Second):
		t.Fatal("serve did not stop before its shutdown deadline")
	}
}

func TestServeReturnsListenerFailure(t *testing.T) {
	t.Parallel()
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), testKind())
	workers := h.Start(nil)
	var listenConfig net.ListenConfig
	occupied, err := listenConfig.Listen(t.Context(), "tcp", ":0")
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := occupied.Close(); closeErr != nil {
			t.Errorf("close occupied listener: %v", closeErr)
		}
	}()
	address, ok := occupied.Addr().(*net.TCPAddr)
	if !ok {
		t.Fatalf("occupied listener address has type %T", occupied.Addr())
	}
	port := address.Port
	cfg := serveTestConfig(t)
	cfg.healthPort = port
	err = serve(t.Context(), cfg, h.Store, workers, prometheus.NewRegistry(), nil, nil)
	if err == nil || !strings.Contains(err.Error(), "health listener failed") {
		t.Fatalf("serve error = %v, want health listener failure", err)
	}
}

func TestStopServersReportsWorkerShutdownDeadline(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	stopped := make(chan error)
	err := waitForShutdown(ctx, stopped)
	if err == nil || !strings.Contains(err.Error(), "worker shutdown deadline elapsed") {
		t.Fatalf("shutdown error = %v, want worker deadline", err)
	}
}

func serveTestConfig(t *testing.T) config {
	t.Helper()
	healthPort := freePort(t)
	metricsPort := freePort(t)
	for metricsPort == healthPort {
		metricsPort = freePort(t)
	}
	return config{
		healthPort:  healthPort,
		metricsPort: metricsPort,
		stopTimeout: time.Second,
	}
}

func freePort(t *testing.T) int {
	t.Helper()
	var listenConfig net.ListenConfig
	listener, err := listenConfig.Listen(t.Context(), "tcp", ":0")
	if err != nil {
		t.Fatal(err)
	}
	address, ok := listener.Addr().(*net.TCPAddr)
	if !ok {
		t.Fatalf("listener address has type %T", listener.Addr())
	}
	port := address.Port
	if err := listener.Close(); err != nil {
		t.Fatal(err)
	}
	return port
}

func waitForHealth(t *testing.T, port int) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	client := &http.Client{Timeout: 100 * time.Millisecond}
	url := fmt.Sprintf("http://127.0.0.1:%d/health", port)
	for {
		request, requestErr := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
		if requestErr != nil {
			t.Fatal(requestErr)
		}
		response, err := client.Do(request)
		if err == nil {
			if closeErr := response.Body.Close(); closeErr != nil {
				t.Fatalf("close health response: %v", closeErr)
			}
			if response.StatusCode == http.StatusOK {
				return
			}
		}
		select {
		case <-ctx.Done():
			t.Fatalf("health listener did not start: %v", err)
		case <-time.After(10 * time.Millisecond):
		}
	}
}

func TestWorkerParentSurvivesSignal(t *testing.T) {
	t.Parallel()
	signalCtx, cancel := context.WithCancel(context.Background())
	parent, stop := workerParent(signalCtx)
	defer stop()
	cancel()
	if signalCtx.Err() == nil {
		t.Fatal("signal context was not cancelled")
	}
	if err := parent.Err(); err != nil {
		t.Fatalf("signal cancelled the worker parent before drain: %v", err)
	}
}

// blockingHandler holds a lease until its context is cancelled. Returning Abort
// writes nothing, which is what today's Stop path leaves leased.
type blockingHandler struct {
	entered chan struct{}
	release chan struct{}
}

func (h blockingHandler) Work(ctx context.Context, _ *queue.Run) queue.Outcome {
	close(h.entered)
	select {
	case <-ctx.Done():
		return queue.Abort()
	case <-h.release:
		return queue.Done()
	}
}

func (blockingHandler) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

func TestServeDrainRefundsLiveLease(t *testing.T) {
	t.Parallel()
	kind := testKind()
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), kind)
	entered := make(chan struct{})
	release := make(chan struct{})
	workers := h.Start(map[string]queue.Handler{kind.Name: blockingHandler{entered: entered, release: release}})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	if _, err := h.Store.Enqueue(ctx, queue.NewJob{
		Key: "live", Tenant: "owner", Kind: kind.Name, Format: 1, Step: kind.Steps[0],
	}); err != nil {
		t.Fatal(err)
	}
	select {
	case <-entered:
	case <-time.After(5 * time.Second):
		t.Fatal("handler did not take the lease")
	}
	before, err := h.Store.Get(ctx, "live")
	if err != nil || before.State != queue.StateLeased || before.Attempts < 1 || before.Token == 0 {
		t.Fatalf("pre-shutdown claim: %+v %v", before, err)
	}
	cfg := serveTestConfig(t)
	cfg.stopTimeout = 200 * time.Millisecond
	done := make(chan error, 1)
	go func() {
		done <- serve(ctx, cfg, h.Store, workers, prometheus.NewRegistry(), nil, nil)
	}()
	waitForHealth(t, cfg.healthPort)
	cancel()
	select {
	case serveErr := <-done:
		if serveErr != nil && !errors.Is(serveErr, context.DeadlineExceeded) {
			t.Fatalf("serve returned unexpected error: %v", serveErr)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("serve did not return")
	}
	// serve closed the store. Read the row on a new connection.
	readCtx, readCancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer readCancel()
	conn, err := pgx.Connect(readCtx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := conn.Close(readCtx); closeErr != nil {
			t.Errorf("close reader: %v", closeErr)
		}
	}()
	var state string
	var attempts int
	var token int64
	if err := conn.QueryRow(readCtx, "SELECT state::text, attempts, lease_token FROM queue_jobs WHERE job_key=$1", "live").Scan(&state, &attempts, &token); err != nil {
		t.Fatal(err)
	}
	completedSameToken := state == string(queue.StateCompleted) && token == before.Token
	if state == string(queue.StateLeased) && attempts == before.Attempts {
		t.Fatalf("shutdown left the job leased with the pre-shutdown attempt count %d (token %d)", attempts, token)
	}
	if !completedSameToken && state == string(queue.StateLeased) {
		t.Fatalf("shutdown left a live lease: state=%s attempts=%d token=%d", state, attempts, token)
	}
	if !completedSameToken && attempts >= before.Attempts {
		t.Fatalf("shutdown did not refund the attempt: state=%s attempts=%d before=%d", state, attempts, before.Attempts)
	}
}

func TestServeKeepsStoreOpenForActiveHTTPHandler(t *testing.T) {
	t.Parallel()
	h := queuetest.OpenCopy(t, queueSchema, queuetest.Policy(), testKind())
	workers := h.Start(nil)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	cfg := serveTestConfig(t)
	cfg.stopTimeout = 250 * time.Millisecond
	entered := make(chan struct{})
	release := make(chan struct{})
	register := func(m *http.ServeMux) {
		m.HandleFunc("GET /hold", func(w http.ResponseWriter, _ *http.Request) {
			close(entered)
			<-release
			w.WriteHeader(http.StatusOK)
		})
	}
	done := make(chan error, 1)
	go func() {
		done <- serve(ctx, cfg, h.Store, workers, prometheus.NewRegistry(), nil, register)
	}()
	waitForHealth(t, cfg.healthPort)
	request, err := http.NewRequestWithContext(t.Context(), http.MethodGet, fmt.Sprintf("http://127.0.0.1:%d/hold", cfg.healthPort), nil)
	if err != nil {
		t.Fatal(err)
	}
	clientDone := make(chan error, 1)
	go func() {
		resp, err := (&http.Client{Timeout: 5 * time.Second}).Do(request)
		if err == nil {
			err = resp.Body.Close()
		}
		clientDone <- err
	}()
	select {
	case <-entered:
	case <-time.After(3 * time.Second):
		close(release)
		t.Fatal("handler did not start")
	}
	cancel()
	select {
	case err := <-done:
		if err == nil {
			t.Error("shutdown did not report the blocked handler")
		}
	case <-time.After(3 * time.Second):
		t.Error("shutdown exceeded its deadline")
	}
	if err := h.Store.Ping(t.Context()); err != nil {
		t.Errorf("store closed under active HTTP handler: %v", err)
	}
	close(release)
	if err := <-clientDone; err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(3 * time.Second)
	for h.Store.Ping(t.Context()) == nil {
		if time.Now().After(deadline) {
			t.Fatal("store stayed open after handler returned")
		}
		time.Sleep(10 * time.Millisecond)
	}
}
