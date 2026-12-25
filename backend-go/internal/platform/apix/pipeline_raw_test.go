package apix_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestRawResponsesPreserveBodyAndReason(t *testing.T) {
	const page = "<p>Unsubscribe & confirm</p>"
	headers := map[string]string{"Content-Type": "text/html; charset=utf-8"}
	signed := route(http.MethodPost, "/verify", publicPolicy(), echo)
	signed.Policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
	signed.Verify = func(apix.Input, time.Time) (apix.Principal, *apix.Error) {
		return apix.Principal{}, &apix.Error{Status: 400, Reason: reasonConflict, Raw: []byte(page), Header: headers}
	}
	b := newBench(t, unitOf(
		route(http.MethodGet, "/page", publicPolicy(), func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
			return apix.Output{Raw: []byte(page), Reason: reasonNotFound, Header: headers}, nil
		}),
		route(http.MethodGet, "/error", publicPolicy(), failing(&apix.Error{
			Status: 500, Reason: reasonConflict, Raw: []byte(page), Header: headers,
		})),
		signed,
	))
	for _, tc := range []struct {
		path, method, bucket string
		status               int
		reason               apix.Reason
	}{
		{"/page", http.MethodGet, "2xx", 200, reasonNotFound},
		{"/error", http.MethodGet, "5xx", 500, reasonConflict},
		{"/verify", http.MethodPost, "4xx", 400, reasonConflict},
	} {
		w := b.do(t, request{method: tc.method, path: tc.path})
		if w.Code != tc.status || w.Body.String() != page ||
			w.Header().Get("Content-Type") != headers["Content-Type"] ||
			w.Header().Get("Content-Length") != strconv.Itoa(len(page)) {
			t.Fatalf("%s gave %d %v %q", tc.path, w.Code, w.Header(), w.Body)
		}
		if n := b.requests(t, "things", tc.path, tc.method, tc.bucket, tc.reason); n != 1 {
			t.Errorf("%s gave %v responses with reason %s, want 1", tc.path, n, tc.reason)
		}
	}
	if b.gate.reads != 0 {
		t.Fatalf("public and signed-link routes read the deletion gate %d times", b.gate.reads)
	}
}

func TestInputHeaderValuesPreservesRepeatedAllowedHeaders(t *testing.T) {
	policy := publicPolicy()
	policy.Headers = []string{"X-App-Build"}
	b := newBench(t, unitOf(route(http.MethodGet, "/flags", policy, func(_ context.Context, _ apix.Call, in apix.Input) (apix.Output, error) {
		return apix.Output{Body: map[string]any{
			"first": in.Header("X-App-Build"), "all": in.HeaderValues("x-app-build"),
			"hidden": in.HeaderValues("Authorization"),
		}}, nil
	})))
	r := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/flags", nil)
	r.Header.Add("X-App-Build", "500")
	r.Header.Add("X-App-Build", "1")
	r.Header.Set("Authorization", "test")
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	if w.Code != http.StatusOK || w.Body.String() != `{"all":["500","1"],"first":"500","hidden":null}` {
		t.Fatalf("got %d %s", w.Code, w.Body)
	}
}
