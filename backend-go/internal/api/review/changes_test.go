package review_test

import (
	"bytes"
	"context"
	"encoding/json"
	"math/big"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type journalReader struct{}

func (journalReader) Changes(_ context.Context, _ apix.Call, cursor string) (review.ChangesPage, error) {
	switch cursor {
	case "missing":
		return review.ChangesPage{}, review.InvalidChangeCursor()
	case "deleting":
		return review.ChangesPage{}, review.ChangesGateBusy()
	default:
		return review.ChangesPage{Changes: []review.Change{}}, nil
	}
}

type spaceReader struct {
	routeErr    error
	cell        string
	activeOwner bool
}

func (s spaceReader) SpaceRoute(context.Context, apix.Call) (string, bool, error) {
	return s.cell, s.activeOwner, s.routeErr
}

func (spaceReader) SpaceChanges(_ context.Context, _ apix.Call, cursor *big.Int, limit int) (review.SpaceChangesPage, error) {
	if cursor.Cmp(big.NewInt(8)) > 0 {
		return review.SpaceChangesPage{}, &review.CursorResyncError{Ahead: true, Bound: 8, Epoch: 3}
	}
	if cursor.Sign() == 0 {
		return review.SpaceChangesPage{}, &review.CursorResyncError{Bound: 1, Epoch: 3}
	}
	if limit == 1 {
		return review.SpaceChangesPage{}, review.ErrCellContention
	}
	return review.SpaceChangesPage{Rows: []review.SpaceRow{}, Entries: []review.SpaceChangeEntry{}, Head: 8, Epoch: 3, NextCursor: 8}, nil
}

func requestChanges(t *testing.T, handler http.Handler, url, owner string, status int) *httptest.ResponseRecorder {
	t.Helper()
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, url, nil)
	if owner != "" {
		request.Header.Set("Authorization", apitest.Bearer(owner))
	}
	rec := httptest.NewRecorder()
	handler.ServeHTTP(rec, request)
	if rec.Code != status {
		t.Fatalf("%s returned %d: %s, want %d", url, rec.Code, rec.Body, status)
	}
	return rec
}

func wantJSON(t *testing.T, got *httptest.ResponseRecorder, want string) {
	t.Helper()
	var actual, expected any
	if err := json.Unmarshal(got.Body.Bytes(), &actual); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal([]byte(want), &expected); err != nil {
		t.Fatal(err)
	}
	actualJSON, actualErr := json.Marshal(actual)
	expectedJSON, expectedErr := json.Marshal(expected)
	if actualErr != nil || expectedErr != nil || !bytes.Equal(actualJSON, expectedJSON) {
		t.Fatalf("got %s, want %s", got.Body, want)
	}
}

func TestChangesDisabledBeforeAuthOrValidation(t *testing.T) {
	t.Parallel()
	unit := review.ChangesUnit(nil, nil, false, false)
	kit := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	wantJSON(t, requestChanges(t, kit.Handler(), "/v1/review/changes?cursor="+strings.Repeat("a", 257), "", 404),
		`{"detail":"review_surface_disabled"}`)
	wantJSON(t, requestChanges(t, kit.Handler(), "/v1/spaces/not-the-owner/changes?cursor=invalid", "", 503),
		`{"detail":{"code":"spaces_sync_api_disabled","retryable":false}}`)
	for _, route := range review.Unit(nil, true, func() bool { return true }).Routes {
		if strings.HasSuffix(route.Pattern, "/changes") {
			t.Fatalf("staging route in Slice A: %s", route.Pattern)
		}
	}
}

func TestReviewChangesWire(t *testing.T) {
	t.Parallel()
	kit := apitest.Open(t, review.ChangesUnit(journalReader{}, nil, true, false),
		apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	const path = "/v1/review/changes"
	const owner = "uid-test-a2"
	wantJSON(t, requestChanges(t, kit.Handler(), path, owner, 200), `{"changes":[],"next_cursor":null}`)
	wantJSON(t, requestChanges(t, kit.Handler(), path+"?cursor=missing", owner, 409), `{"detail":"Invalid change cursor"}`)
	rec := requestChanges(t, kit.Handler(), path+"?cursor=deleting", owner, 503)
	wantJSON(t, rec, `{"detail":"account_gate_busy"}`)
	if rec.Header().Get("Retry-After") != "2" {
		t.Fatalf("Retry-After = %v", rec.Header())
	}
	long := strings.Repeat("🦬", 257)
	wantJSON(t, requestChanges(t, kit.Handler(), path+"?cursor="+long, owner, 422),
		`{"detail":[{"loc":["query","cursor"],"type":"string_too_long","msg":"String should have at most 256 characters","input":"`+long+`","ctx":{"max_length":256}}]}`)
	requestChanges(t, kit.Handler(), path+"?cursor="+strings.Repeat("🦬", 256), owner, 200)
	requestChanges(t, kit.Handler(), path+"?cursor=missing&cursor=opaque", owner, 200)
}

func TestSpaceChangesAdmissionAndCursorWire(t *testing.T) {
	t.Parallel()
	const owner = "uid-test-a2"
	const path = "/v1/spaces/" + owner + "/changes"
	kit := apitest.Open(t, review.ChangesUnit(nil, spaceReader{cell: "cell1", activeOwner: true}, false, true),
		apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, tc := range []struct {
		url, body string
		code      int
	}{
		{path + "?cursor=1", `{"entries":[],"rows":[],"next_cursor":8,"head":8,"epoch":3}`, 200},
		{path + "?cursor=9223372036854775808", `{"detail":{"code":"resync_required","reason":"cursor_ahead_of_head","head":8,"epoch":3}}`, 425},
		{path, `{"detail":{"code":"resync_required","reason":"cursor_below_floor","floor":1,"epoch":3}}`, 425},
		{path + "?cursor=1&limit=1", `{"detail":{"code":"cell_contention","retryable":true}}`, 503},
		{"/v1/spaces/another/changes", `{"detail":"Space not found"}`, 404},
		{"/v1/spaces/" + owner + "%21/changes", `{"detail":"Space not found"}`, 404},
		{"/v1/spaces/another/changes?cursor=oops&limit=501",
			`{"detail":[{"type":"int_parsing","loc":["query","cursor"],"msg":"Input should be a valid integer, unable to parse string as an integer","input":"oops"},{"type":"less_than_equal","loc":["query","limit"],"msg":"Input should be less than or equal to 500","input":"501","ctx":{"le":500}}]}`, 422},
	} {
		wantJSON(t, requestChanges(t, kit.Handler(), tc.url, owner, tc.code), tc.body)
	}
}

func TestSpaceDirectoryRefusals(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		reader spaceReader
		body   string
		code   int
	}{
		{spaceReader{cell: "cell1"}, `{"detail":"Space not found"}`, 404},
		{spaceReader{cell: "firestore", activeOwner: true}, `{"detail":{"code":"space_not_cell_served","retryable":false}}`, 503},
		{spaceReader{cell: "another-cell", activeOwner: true}, `{"detail":{"code":"directory_routing_unavailable","retryable":true}}`, 503},
		{spaceReader{routeErr: context.Canceled}, `{"detail":{"code":"directory_routing_unavailable","retryable":true}}`, 503},
	} {
		kit := apitest.Open(t, review.ChangesUnit(nil, tc.reader, false, true),
			apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
		wantJSON(t, requestChanges(t, kit.Handler(), "/v1/spaces/uid-test-a2/changes", "uid-test-a2", tc.code), tc.body)
	}
}

func TestReviewDisabledBeforeAuthOrValidation(t *testing.T) {
	t.Parallel()
	kit := apitest.Open(t, review.Unit(nil, false, func() bool { return true }), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	for _, url := range []string{"/v1/entities", "/v1/review/open-loops?time_zone=" + strings.Repeat("a", 65)} {
		wantJSON(t, requestChanges(t, kit.Handler(), url, "", 404), `{"detail":"review_surface_disabled"}`)
	}
}
