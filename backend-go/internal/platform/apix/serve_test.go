package apix_test

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// running is a server listening on two loopback ports.
type running struct {
	*bench
	api, ops string
	stop     context.CancelFunc
	ended    chan error
	client   *http.Client
}

func serve(t *testing.T, unit apix.Unit, probes map[string]func(context.Context) error, options ...benchOption) *running {
	t.Helper()
	options = append([]benchOption{withConfig(func(c *apix.Config) {
		c.Addr, c.OpsAddr, c.ShutdownTimeout = "127.0.0.1:0", "127.0.0.1:0", 5*time.Second
	})}, options...)
	b := newBench(t, unit, options...)
	for name, probe := range probes {
		if err := b.server.AddReadiness(name, probe); err != nil {
			t.Fatal(err)
		}
	}
	ctx, stop := context.WithCancel(context.Background())
	r := &running{bench: b, stop: stop, ended: make(chan error, 1), client: &http.Client{Timeout: 10 * time.Second}}
	go func() { r.ended <- b.server.Serve(ctx) }()
	t.Cleanup(func() {
		stop()
		r.client.CloseIdleConnections()
	})
	deadline := time.Now().Add(10 * time.Second)
	for {
		api, ops := b.server.Addrs()
		if api != nil && ops != nil {
			r.api, r.ops = "http://"+api.String(), "http://"+ops.String()
			return r
		}
		select {
		case err := <-r.ended:
			t.Fatalf("Serve ended before listening: %v", err)
		default:
		}
		if time.Now().After(deadline) {
			t.Fatal("Serve did not listen within 10s")
		}
		time.Sleep(time.Millisecond)
	}
}

func (r *running) get(t *testing.T, url string, headers map[string]string) (int, string) {
	t.Helper()
	status, body, err := r.fetch(t.Context(), url, headers)
	if err != nil {
		t.Fatalf("GET %s: %v", url, err)
	}
	return status, body
}

// fetch is get without the test: safe to call from another goroutine.
func (r *running) fetch(ctx context.Context, url string, headers map[string]string) (int, string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return 0, "", err
	}
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	resp, err := r.client.Do(req)
	if err != nil {
		return 0, "", err
	}
	body, err := io.ReadAll(resp.Body)
	return resp.StatusCode, string(body), errors.Join(err, resp.Body.Close())
}

// until polls a condition that another goroutine makes true.
func until(t *testing.T, what string, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(10 * time.Second)
	for !condition() {
		if time.Now().After(deadline) {
			t.Fatalf("timed out waiting for %s", what)
		}
		time.Sleep(time.Millisecond)
	}
}

func asUser() map[string]string {
	return map[string]string{"Authorization": "Bearer " + testAdminKey + testUID}
}

func TestServeListensOnTwoPortsAndKeepsMetricsOffTheAPIPort(t *testing.T) {
	t.Parallel()
	r := serve(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)), nil)

	if status, body := r.get(t, r.api+"/v1/things/7", asUser()); status != http.StatusOK || !strings.Contains(body, `"id":"7"`) {
		t.Fatalf("the API answered %d %s", status, body)
	}
	if status, _ := r.get(t, r.ops+"/healthz", nil); status != http.StatusOK {
		t.Fatalf("/healthz = %d", status)
	}
	if status, _ := r.get(t, r.ops+"/readyz", nil); status != http.StatusOK {
		t.Fatalf("/readyz = %d", status)
	}
	status, metrics := r.get(t, r.ops+"/metrics", nil)
	if status != http.StatusOK || !strings.Contains(metrics, `omi_api_requests_total{method="GET",reason="admin_impersonation",route="/v1/things/{id}",status_class="2xx",unit="things"} 1`) {
		t.Fatalf("/metrics = %d without the request counter:\n%s", status, metrics)
	}
	for _, path := range []string{"/metrics", "/healthz", "/readyz"} {
		if status, _ := r.get(t, r.api+path, nil); status != http.StatusNotFound {
			t.Errorf("the API port answered %d for %s", status, path)
		}
	}
	// The ops port serves no route.
	if status, _ := r.get(t, r.ops+"/v1/things/7", asUser()); status != http.StatusNotFound {
		t.Errorf("the ops port served an API route (%d)", status)
	}
	r.stop()
	if err := <-r.ended; err != nil {
		t.Fatalf("Serve returned %v after a clean stop", err)
	}
}

func TestReadyzAsksEveryProbeAndHidesItsError(t *testing.T) {
	t.Parallel()
	down := make(chan struct{})
	r := serve(t, unitOf(route("GET", "/v1/public", publicPolicy(), echo)), map[string]func(context.Context) error{
		"redis": func(context.Context) error {
			select {
			case <-down:
				return errors.New("dial 10.0.0.7:6379: private detail")
			default:
				return nil
			}
		},
	})
	if status, _ := r.get(t, r.ops+"/readyz", nil); status != http.StatusOK {
		t.Fatalf("/readyz = %d with every probe answering", status)
	}
	close(down)
	status, body := r.get(t, r.ops+"/readyz", nil)
	if status != http.StatusServiceUnavailable || !strings.Contains(body, "redis unavailable") || strings.Contains(body, "private") {
		t.Fatalf("/readyz = %d %q", status, body)
	}
	// Liveness does not depend on a dependency.
	if status, _ := r.get(t, r.ops+"/healthz", nil); status != http.StatusOK {
		t.Fatalf("/healthz = %d with a dependency down", status)
	}
}

// Shutdown: /readyz turns 503 first, the request in flight finishes and is answered, then
// Serve returns nil.
func TestServeDrainsTheRequestInFlight(t *testing.T) {
	t.Parallel()
	started, release := make(chan struct{}), make(chan struct{})
	handler := func(_ context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		close(started)
		<-release
		// The grace has not ended, so the call is still live and may commit.
		return apix.Output{Body: call.Err() == nil}, nil
	}
	r := serve(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), handler)), nil)
	type answer struct {
		status int
		body   string
		err    error
	}
	answered := make(chan answer, 1)
	go func() {
		status, body, err := r.fetch(context.Background(), r.api+"/v1/things/7", asUser())
		answered <- answer{status, body, err}
	}()
	<-started
	r.stop()
	until(t, "/readyz to turn 503", func() bool {
		status, _ := r.get(t, r.ops+"/readyz", nil)
		return status == http.StatusServiceUnavailable
	})
	select {
	case err := <-r.ended:
		t.Fatalf("Serve returned (%v) with a request in flight and grace left", err)
	default:
	}
	close(release)
	if got := <-answered; got.err != nil || got.status != http.StatusOK || got.body != "true" {
		t.Fatalf("the request in flight was answered %d %q (%v)", got.status, got.body, got.err)
	}
	if err := <-r.ended; err != nil {
		t.Fatalf("Serve returned %v after a clean drain", err)
	}
}

// When the grace ends with a request still running, its Call reports an error, so a fenced
// write that has not committed commits nothing; the request is counted with reason
// shutdown, and Serve says the drain was not clean.
func TestServeGraceElapsedEndsEveryCall(t *testing.T) {
	t.Parallel()
	started, finished := make(chan struct{}), make(chan struct{})
	var atGraceEnd error
	handler := func(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		close(started)
		<-ctx.Done()
		atGraceEnd = call.Err()
		close(finished)
		return apix.Output{}, ctx.Err()
	}
	r := serve(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), handler)), nil,
		withConfig(func(c *apix.Config) { c.ShutdownTimeout = 50 * time.Millisecond }))
	clientSaw := make(chan int, 1)
	go func() {
		status, _, err := r.fetch(context.Background(), r.api+"/v1/things/7", asUser())
		if err != nil {
			status = -1 // the connection was closed
		}
		clientSaw <- status
	}()
	<-started
	r.stop()
	err := <-r.ended
	if err == nil || !strings.Contains(err.Error(), "shutdown deadline elapsed") {
		t.Fatalf("Serve returned %v", err)
	}
	<-finished
	if atGraceEnd == nil {
		t.Fatal("Call.Err was nil after the grace ended")
	}
	until(t, "the request to be counted", func() bool {
		return r.requests(t, "things", "/v1/things/{id}", "GET", "5xx", apix.ReasonShutdown) == 1
	})
	// The client gets the retryable 503 or a closed connection, never a success.
	if status := <-clientSaw; status != -1 && status != http.StatusServiceUnavailable {
		t.Fatalf("the client was answered %d", status)
	}
}

func TestServeRefusesAMissingAddressOrGrace(t *testing.T) {
	t.Parallel()
	cases := map[string]func(*apix.Config){
		"no API address":   func(c *apix.Config) { c.OpsAddr, c.ShutdownTimeout = "127.0.0.1:0", time.Second },
		"no ops address":   func(c *apix.Config) { c.Addr, c.ShutdownTimeout = "127.0.0.1:0", time.Second },
		"no shutdown time": func(c *apix.Config) { c.Addr, c.OpsAddr = "127.0.0.1:0", "127.0.0.1:0" },
	}
	for name, edit := range cases {
		b := newServer(t, withConfig(edit))
		if err := b.server.Serve(t.Context()); err == nil {
			t.Errorf("%s: Serve started", name)
		}
	}
}

func TestMountAndAddReadinessAreRefusedOnceServing(t *testing.T) {
	t.Parallel()
	r := serve(t, unitOf(route("GET", "/v1/public", publicPolicy(), echo)), nil)
	late := apix.Unit{Name: "late", Routes: []apix.Route{route("GET", "/v1/late", publicPolicy(), echo)}, Reasons: []apix.Reason{"late_reason"}}
	if err := r.server.Mount(late); err == nil {
		t.Error("a unit mounted on a serving server")
	}
	if err := r.server.AddReadiness("late", func(context.Context) error { return nil }); err == nil {
		t.Error("a readiness probe was added to a serving server")
	}
	if err := r.server.AddReadiness("", nil); err == nil {
		t.Error("a probe with no name or function was accepted")
	}
}

func TestOpsShutdownSharesAPIGrace(t *testing.T) {
	t.Parallel()
	started := make(chan struct{})
	probe := func(ctx context.Context) error {
		close(started)
		<-ctx.Done()
		return ctx.Err()
	}
	r := serve(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)),
		map[string]func(context.Context) error{"slow": probe},
		withConfig(func(c *apix.Config) { c.ShutdownTimeout = 50 * time.Millisecond }))
	done := make(chan struct{})
	go func() {
		defer close(done)
		// Forced shutdown may close the request before a response is written.
		if status, _, err := r.fetch(t.Context(), r.ops+"/readyz", nil); err == nil && status != http.StatusServiceUnavailable {
			t.Errorf("draining probe returned %d", status)
		}
	}()
	select {
	case <-started:
	case <-done:
		t.Fatal("request ended before hitting probe")
	}
	r.stop()
	select {
	case err := <-r.ended:
		if !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("forced ops shutdown returned %v", err)
		}
	case <-time.After(time.Second):
		t.Fatal("ops took a separate two-second grace")
	}
	<-done
}
