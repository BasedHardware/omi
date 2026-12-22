package apix_test

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func streaming(stream func(ctx context.Context, call apix.Call, w apix.StreamWriter) error) apix.HandlerFunc {
	return func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		return apix.Output{Header: map[string]string{"Content-Type": "text/event-stream"}, StreamWithCall: stream}, nil
	}
}

func streamPolicy() apix.Policy {
	p := userPolicy()
	p.Timeout = apix.TimeoutStream
	return p
}

func TestStreamWritesAfterTheHeadersAndIsCountedOnce(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), streaming(
		func(_ context.Context, call apix.Call, w apix.StreamWriter) error {
			for i := range 3 {
				if _, err := fmt.Fprintf(w, "data: %s %d\n\n", call.Tenant(), i); err != nil {
					return err
				}
				if err := w.Flush(); err != nil {
					return err
				}
			}
			return call.Err()
		}))))
	got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID})
	want := "data: uid-test-1 0\n\ndata: uid-test-1 1\n\ndata: uid-test-1 2\n\n"
	if got.Code != http.StatusOK || got.Body.String() != want || !got.Flushed {
		t.Fatalf("got %d %q flushed=%v", got.Code, got.Body, got.Flushed)
	}
	if got.Header().Get("Content-Type") != "text/event-stream" {
		t.Fatalf("content type %q", got.Header().Get("Content-Type"))
	}
	if n := b.counter(t, "omi_api_requests_total", map[string]string{"unit": "things"}); n != 1 {
		t.Fatalf("the stream was counted %v times", n)
	}
}

// A stream that needs no Call is the plain Stream field, with the signature the first
// stubs published.
func TestPlainStreamRunsWithoutACall(t *testing.T) {
	t.Parallel()
	plain := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		return apix.Output{Status: 206, Stream: func(_ context.Context, w apix.StreamWriter) error {
			_, err := w.Write([]byte("chunk"))
			return err
		}}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), plain)))
	got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID})
	if got.Code != http.StatusPartialContent || got.Body.String() != "chunk" {
		t.Fatalf("got %d %q", got.Code, got.Body)
	}
}

// Once the headers are out the status cannot change: a failed stream keeps its status and
// is told apart by its reason.
func TestStreamFailureKeepsTheStatusAndRecordsTheReason(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		err    error
		reason apix.Reason
	}{
		{"an unclassified fault", errors.New("upstream reset"), apix.ReasonUnknown},
		{"a declared reason", &apix.Error{Status: 409, Reason: reasonConflict, Detail: "x"}, reasonConflict},
	}
	for _, tc := range cases {
		b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), streaming(
			func(_ context.Context, _ apix.Call, w apix.StreamWriter) error {
				if _, err := w.Write([]byte("data: 1\n\n")); err != nil {
					return err
				}
				return tc.err
			}))))
		got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID})
		if got.Code != http.StatusOK || got.Body.String() != "data: 1\n\n" {
			t.Errorf("%s: got %d %q", tc.name, got.Code, got.Body)
		}
		if n := b.requests(t, "things", "/v1/things/stream", "GET", "2xx", tc.reason); n != 1 {
			t.Errorf("%s: %s counted %v times", tc.name, tc.reason, n)
		}
	}
}

func TestStreamPanicIsRecordedOnce(t *testing.T) {
	t.Parallel()
	b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), streaming(
		func(context.Context, apix.Call, apix.StreamWriter) error { panic("private words") }))))
	b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID})
	if n := b.requests(t, "things", "/v1/things/stream", "GET", "2xx", apix.ReasonPanic); n != 1 {
		t.Fatalf("panic counted %v times", n)
	}
	if lines := b.logs.lines(t); len(lines) != 1 || lines[0]["stack"] == nil {
		t.Fatalf("log lines: %v", lines)
	}
}

// A stream is bounded by Config.StreamMax, and its Call reports the end.
func TestStreamIsBoundedByStreamMax(t *testing.T) {
	t.Parallel()
	var atEnd error
	b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), streaming(
		func(ctx context.Context, call apix.Call, _ apix.StreamWriter) error {
			<-ctx.Done()
			atEnd = call.Err()
			return ctx.Err()
		}))), withConfig(func(c *apix.Config) { c.StreamMax = 40 * time.Millisecond }))
	got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID})
	if got.Code != http.StatusOK || atEnd == nil {
		t.Fatalf("got %d, Call.Err at the bound = %v", got.Code, atEnd)
	}
	if n := b.requests(t, "things", "/v1/things/stream", "GET", "2xx", apix.ReasonDeadline); n != 1 {
		t.Fatalf("deadline counted %v times", n)
	}
}

func TestUpstreamSurvivesHandlerDeadlineUntilStreamMax(t *testing.T) {
	t.Parallel()
	handler := func(ctx context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
		upstream := apix.StreamContext(ctx)
		return apix.Output{Stream: func(stream context.Context, _ apix.StreamWriter) error {
			<-ctx.Done()
			if upstream.Err() != nil {
				t.Error("handler deadline ended upstream")
			}
			select {
			case <-upstream.Done():
				if !errors.Is(stream.Err(), context.DeadlineExceeded) {
					t.Error("upstream ended before stream limit")
				}
			case <-time.After(2 * time.Second):
				t.Error("stream limit did not stop upstream")
			}
			return stream.Err()
		}}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/stream", streamPolicy(), handler)), withTimeout(40*time.Millisecond), withConfig(func(c *apix.Config) { c.StreamMax = 200 * time.Millisecond }))
	if got := b.do(t, request{method: "GET", path: "/v1/things/stream", uid: testUID}); got.Code != http.StatusOK {
		t.Fatal(got.Code)
	}
}
