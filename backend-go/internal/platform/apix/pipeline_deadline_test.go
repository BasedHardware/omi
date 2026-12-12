package apix_test

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// A1. Reproduces TimeoutMiddleware's 504, backend/utils/other/timeout.py:154-158 (empty
// body, no content type; recorded as timeout.deadline), for a handler that fails at the
// deadline. Departs for one that succeeds late: its result is served, because the work it
// reports is done.
func TestA1DeadlineErrorIs504AndLateSuccessIsServed(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	var afterDeadline error
	failsLate := func(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		<-ctx.Done()
		afterDeadline = call.Err()
		return apix.Output{}, ctx.Err()
	}
	succeedsLate := func(ctx context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
		<-ctx.Done()
		return apix.Output{Body: map[string]bool{"committed": true}}, nil
	}
	b := newBench(t, unitOf(
		route("POST", "/v1/things/slow", userPolicy(), failsLate),
		route("POST", "/v1/things/late", userPolicy(), succeedsLate),
	), withTimeout(40*time.Millisecond))

	got := b.do(t, request{method: "POST", path: "/v1/things/slow", uid: testUID})
	python := v.Timeout.Deadline
	if got.Code != python.Status || got.Body.String() != python.Body || got.Header().Get("Content-Type") != "" {
		t.Fatalf("got %d %q %q", got.Code, got.Body, got.Header().Get("Content-Type"))
	}
	if python.ContentType != nil {
		t.Fatalf("Python's 504 now has content type %q", *python.ContentType)
	}
	if afterDeadline == nil {
		t.Fatal("Call.Err was nil after the deadline: a fenced write could still commit")
	}
	if n := b.requests(t, "things", "/v1/things/slow", "POST", "5xx", apix.ReasonDeadline); n != 1 {
		t.Fatalf("deadline counted %v times", n)
	}

	late := b.do(t, request{method: "POST", path: "/v1/things/late", uid: testUID})
	if late.Code != http.StatusOK || late.Body.String() != `{"committed":true}` {
		t.Fatalf("a late success answered %d %s", late.Code, late.Body)
	}
}

type slowAuth struct{}

func (slowAuth) Authenticate(ctx context.Context, _ apix.AuthClass, _ apix.Input) (apix.Principal, *apix.Error) {
	<-ctx.Done()
	return apix.Principal{}, &apix.Error{Status: 503, Reason: apix.ReasonAuthUnavailable, Detail: "unavailable"}
}

// The timer wraps the whole request in Python (the middleware is outermost,
// backend/main.py:201), so a slow authenticator is a 504 too.
func TestDeadlineBoundsAuthentication(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	ran := false
	handler := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
		ran = true
		return apix.Output{}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", policy, handler)),
		withTimeout(40*time.Millisecond), withAuth(apix.AuthFirebaseUser, slowAuth{}))
	got := b.do(t, request{method: "GET", path: "/v1/things/7"})
	if got.Code != http.StatusGatewayTimeout || got.Body.Len() != 0 || ran {
		t.Fatalf("got %d %q ran=%v", got.Code, got.Body, ran)
	}
	if n := b.requests(t, "things", "/v1/things/{id}", "GET", "5xx", apix.ReasonDeadline); n != 1 {
		t.Fatalf("deadline counted %v times", n)
	}
}

// Reproduces the clock-skew refusal, timeout.py:108-125, through the shell for every
// recorded header, with the clock fixed at the recorder's.
func TestClockSkewMatchesPythonThroughTheShell(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	seconds := int64(v.Timeout.Now)
	now := time.Unix(seconds, int64((v.Timeout.Now-float64(seconds))*float64(time.Second)))
	b := newBench(t, unitOf(route("GET", "/v1/public", publicPolicy(), echo)), withClock(clock.Fixed{T: now}))
	refused := 0
	for _, tc := range v.Timeout.Skew {
		req := request{method: "GET", path: "/v1/public"}
		if tc.Header != nil {
			req.headers = map[string]string{"X-Request-Start-Time": *tc.Header}
		}
		got := b.do(t, req)
		if got.Code != tc.Status {
			t.Errorf("header %v: Go %d, Python %d", tc.Header, got.Code, tc.Status)
			continue
		}
		if tc.Status == http.StatusRequestTimeout {
			refused++
			if !sameBody(t, got.Body.Bytes(), tc.Body) {
				t.Errorf("header %q: body %s", *tc.Header, got.Body)
			}
		}
	}
	if refused == 0 {
		t.Fatal("no recorded header was refused: the vectors lost their 408 cases")
	}
	if n := b.requests(t, "things", "/v1/public", "GET", "4xx", apix.ReasonClockSkew); n != float64(refused) {
		t.Fatalf("clock_skew counted %v times, want %d", n, refused)
	}
}

// A2. A client that leaves cancels its call; nothing is written, and the request is
// counted client_closed.
func TestA2ClientDisconnectCancelsTheCall(t *testing.T) {
	t.Parallel()
	started := make(chan struct{})
	var afterLeaving error
	handler := func(ctx context.Context, call apix.Call, _ apix.Input) (apix.Output, error) {
		close(started)
		<-ctx.Done()
		afterLeaving = call.Err()
		return apix.Output{}, ctx.Err()
	}
	b := newBench(t, unitOf(route("POST", "/v1/things/{id}", userPolicy(), handler)))
	ctx, leave := context.WithCancel(t.Context())
	go func() {
		<-started
		leave()
	}()
	got := b.doContext(t, ctx, request{method: "POST", path: "/v1/things/7", uid: testUID})
	if afterLeaving == nil {
		t.Fatal("Call.Err was nil after the client left: an uncommitted fenced write would commit")
	}
	if got.Body.Len() != 0 || got.Flushed {
		t.Fatalf("something was written to a client that left: %q", got.Body)
	}
	if n := b.counter(t, "omi_api_requests_total", map[string]string{"unit": "things", "reason": string(apix.ReasonClientClosed)}); n != 1 {
		t.Fatalf("client_closed counted %v times", n)
	}
	if n := b.seriesWithReason(t, apix.ReasonUnknown) + b.seriesWithReason(t, apix.ReasonDeadline); n != 0 {
		t.Fatal("a client disconnect was counted as a server fault")
	}
}

// D9. A body over Policy.MaxBodyBytes is 413 before the handler runs, whether or not the
// client declared its length.
func TestBodyOverTheBoundIs413(t *testing.T) {
	t.Parallel()
	ran := 0
	handler := func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
		ran++
		return apix.Output{Body: len(in.Body)}, nil
	}
	b := newBench(t, unitOf(route("POST", "/v1/things", userPolicy(), handler))) // the bound is 1 KiB

	atBound := b.do(t, request{method: "POST", path: "/v1/things", uid: testUID, body: strings.Repeat("x", 1<<10)})
	if atBound.Code != http.StatusOK || atBound.Body.String() != "1024" {
		t.Fatalf("a body at the bound answered %d %s", atBound.Code, atBound.Body)
	}
	over := b.do(t, request{method: "POST", path: "/v1/things", uid: testUID, body: strings.Repeat("x", 1<<10+1)})
	if over.Code != http.StatusRequestEntityTooLarge || !sameBody(t, over.Body.Bytes(), detailOf("Request body too large")) {
		t.Fatalf("got %d %s", over.Code, over.Body)
	}
	// No declared length: the read itself is bounded.
	chunked := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/things",
		io.MultiReader(strings.NewReader(strings.Repeat("x", 1<<10)), strings.NewReader("y")))
	chunked.Header.Set("Authorization", "Bearer "+testAdminKey+testUID)
	if chunked.ContentLength != -1 {
		t.Fatalf("the test request declares a length (%d)", chunked.ContentLength)
	}
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, chunked)
	if w.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("an undeclared long body answered %d", w.Code)
	}
	if ran != 1 {
		t.Fatalf("the handler ran %d times, want once", ran)
	}
	if n := b.requests(t, "things", "/v1/things", "POST", "4xx", apix.ReasonBodyTooLarge); n != 2 {
		t.Fatalf("body_too_large counted %v times", n)
	}
}

// A route that takes no body never reads one.
func TestBodyNoneRouteReadsNothing(t *testing.T) {
	t.Parallel()
	policy := userPolicy()
	policy.MaxBodyBytes = apix.BodyNone
	handler := func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
		return apix.Output{Body: in.Body == nil}, nil
	}
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", policy, handler)))
	body := &countingReader{r: strings.NewReader(strings.Repeat("x", 1<<20))}
	r := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/things/7", body)
	r.Header.Set("Authorization", "Bearer "+testAdminKey+testUID)
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	if w.Code != http.StatusOK || w.Body.String() != "true" || body.n != 0 {
		t.Fatalf("got %d %s after reading %d bytes", w.Code, w.Body, body.n)
	}
}

type countingReader struct {
	r io.Reader
	n int
}

func (c *countingReader) Read(p []byte) (int, error) {
	n, err := c.r.Read(p)
	c.n += n
	return n, err
}
