package llmgateway

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/synctest"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type roundTrip func(*http.Request) (*http.Response, error)

func (f roundTrip) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

type timeoutNetError struct{ text string }

func (e timeoutNetError) Error() string { return e.text }
func (timeoutNetError) Timeout() bool   { return true }
func (timeoutNetError) Temporary() bool { return true }

func TestLookupNotesV2CancelIsNotTransient(t *testing.T) {
	t.Parallel()
	started := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		close(started)
		<-r.Context().Done()
	}))
	t.Cleanup(server.Close)
	client := dialTestGateway(t, server.URL, clock.System{})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() {
		_, err := client.LookupNotesV2(ctx, queuetest.Admitting(t, "owner"), uuid.NewString())
		done <- err
	}()
	select {
	case <-started:
		cancel()
	case <-time.After(2 * time.Second):
		t.Fatal("confirm did not reach the server")
	}
	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) {
			t.Fatalf("err = %v, want context.Canceled", err)
		}
		if queue.FromError(err, CauseTransient) != queue.Abort() {
			t.Fatal("queue.FromError did not abort a canceled confirm")
		}
		if call, ok := errors.AsType[*CallError](err); ok {
			t.Fatalf("canceled confirm classified as %v", call)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("canceled confirm did not return")
	}
}

func TestHeaderStallReturnsBeforeReplayHorizon(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	}))
	t.Cleanup(server.Close)
	gateway, err := New(Config{BaseURL: server.URL, ServiceToken: "token", Timeout: 200 * time.Millisecond}, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(gateway.Close)
	c, ok := gateway.(*client)
	if !ok {
		t.Fatalf("gateway type = %T, want *client", gateway)
	}
	transport, ok := c.http.Transport.(*http.Transport)
	if !ok {
		t.Fatalf("transport type = %T, want *http.Transport", c.http.Transport)
	}
	if transport.ResponseHeaderTimeout != 30*time.Second {
		t.Fatalf("ResponseHeaderTimeout = %s", transport.ResponseHeaderTimeout)
	}
	started := time.Now()
	_, err = gateway.LookupNotesV2(t.Context(), queuetest.Admitting(t, "owner"), uuid.NewString())
	if time.Since(started) > 2*time.Second {
		t.Fatalf("hanging confirm waited %s; client timeout must win over the 29-day replay horizon", time.Since(started))
	}
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("client timeout = %v, want context.DeadlineExceeded", err)
	}
	if call, ok := errors.AsType[*CallError](err); ok && call.Cause == CauseRejected {
		t.Fatalf("header stall classified as rejected: %v", call)
	}
}

func TestTransportTimeoutIsTransientWithoutDialText(t *testing.T) {
	t.Parallel()
	gateway, err := New(Config{BaseURL: "https://gateway.test", ServiceToken: "token", Timeout: time.Second}, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(gateway.Close)
	const leaked = "10.1.2.3:443"
	c, ok := gateway.(*client)
	if !ok {
		t.Fatalf("gateway type = %T, want *client", gateway)
	}
	c.http.Transport = roundTrip(func(*http.Request) (*http.Response, error) {
		return nil, timeoutNetError{text: "dial " + leaked + ": i/o timeout"}
	})
	_, err = gateway.LookupNotesV2(t.Context(), queuetest.Admitting(t, "owner"), uuid.NewString())
	call, ok := errors.AsType[*CallError](err)
	if !ok || call.Cause != CauseTransient || call.Transport != "timeout" {
		t.Fatalf("transport timeout = %v", err)
	}
	if strings.Contains(err.Error(), leaked) {
		t.Fatalf("dial text leaked: %s", err.Error())
	}
	if queue.FromError(err, CauseRejected) != queue.Retry(CauseTransient, 0) {
		t.Fatalf("outcome = %#v", queue.FromError(err, CauseRejected))
	}
}

var _ net.Error = timeoutNetError{}

type closeFailure struct {
	*strings.Reader
	closed bool
}

func (b *closeFailure) Close() error {
	b.closed = true
	return errors.New("late close error")
}

func TestAcknowledgedCompletionSurvivesCloseFailure(t *testing.T) {
	t.Parallel()
	c, ok := dialTestGateway(t, "https://gateway.test", clock.System{}).(*client)
	if !ok {
		t.Fatal("unexpected client type")
	}
	body := &closeFailure{Reader: strings.NewReader(okCompletion)}
	c.http.Transport = roundTrip(func(r *http.Request) (*http.Response, error) {
		h := make(http.Header)
		h.Set(idempotencyAck, r.Header.Get(idempotencyHeader))
		return &http.Response{StatusCode: http.StatusOK, Header: h, Body: body}, nil
	})
	text, err := c.Complete(t.Context(), queuetest.Guarded(t, "owner", "job"), prompt())
	if err != nil || text != "{\"title\":\"Example\"}" || !body.closed {
		t.Fatalf("completion %q closed=%v err=%v", text, body.closed, err)
	}
}

func TestRequestDeadlineWinsOverUnrelatedTransportError(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		ctx, cancel := context.WithTimeout(t.Context(), time.Second)
		defer cancel()
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://gateway.test", http.NoBody)
		if err != nil {
			t.Fatal(err)
		}
		c := client{http: &http.Client{Transport: roundTrip(func(r *http.Request) (*http.Response, error) {
			<-r.Context().Done()
			return nil, errors.New("connection reset")
		})}}
		_, err = c.send(queuetest.Admitting(t, "owner"), req, "key", true, true)
		if !errors.Is(err, context.DeadlineExceeded) {
			t.Fatalf("send = %v, want request deadline", err)
		}
	})
}
