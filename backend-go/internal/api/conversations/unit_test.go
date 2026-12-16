package conversations

import (
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/url"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type unusedReader struct{ Reader }

func TestDetailQuery(t *testing.T) {
	t.Parallel()
	kit, err := apitest.Mount(Unit(unusedReader{}, clock.Fixed{}), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/note?include_discarded=garbage", nil)
	req.Header.Set("Authorization", apitest.Bearer("fixture-owner"))
	result := httptest.NewRecorder()
	kit.Handler().ServeHTTP(result, req)
	if result.Code != http.StatusUnprocessableEntity {
		t.Fatalf("invalid filter returned %d: %s", result.Code, result.Body.String())
	}
	explicit := func(name string) string {
		if name == "X-Omi-Recording-Detail" {
			return "1"
		}
		return ""
	}
	for _, tc := range []struct {
		raw          string
		header       func(string) string
		served, poll bool
	}{
		{"status_poll=1&include_discarded=false", nil, true, true},
		{"include_discarded=false", nil, true, false},
		{"source=omi", nil, true, false},
		{"", explicit, false, false},
		{"status_poll=1", explicit, true, true},
		{"status_poll=1&status_poll=1", nil, false, false},
		{"status_poll=0&source=omi", nil, false, false},
		{"status_poll=1&source=omi", nil, true, true},
		{"status_poll=1&include_translations=false", nil, false, false},
		{"include_translations=false", nil, false, false},
		{"status_poll=1&translation_cursor=x", nil, false, false},
	} {
		values, err := url.ParseQuery(tc.raw)
		if err != nil {
			t.Fatal(err)
		}
		header := tc.header
		if header == nil {
			header = func(string) string { return "" }
		}
		query, refused := decodeDetail(apix.Input{
			Path: func(string) string { return "note" }, Query: func(key string) []string { return values[key] },
			Header: header,
		})
		if (refused == nil) != tc.served || (refused != nil && refused.Status != http.StatusServiceUnavailable) {
			t.Errorf("%s: served = %v (%v), want %v", tc.raw, refused == nil, refused, tc.served)
			continue
		}
		if tc.served && (query.ID != "note" || query.StatusPoll != tc.poll) {
			t.Errorf("%s: decoded %+v", tc.raw, query)
		}
		if tc.raw == "include_discarded=false" && (query.IncludeDiscarded == nil || *query.IncludeDiscarded) {
			t.Errorf("decoded %+v", query)
		}
	}
}

func TestSharedProjection(t *testing.T) {
	t.Parallel()
	wire := renderShared(Detail{Title: "A note", Visibility: "public", FolderID: new("private-folder")})
	body, ok := wire.Body.(map[string]any)
	if !ok {
		t.Fatalf("unexpected body %T", wire.Body)
	}
	expected := map[string]bool{
		"id": true, "created_at": true, "started_at": true, "finished_at": true, "language": true,
		"source": true, "status": true, "visibility": true, "structured": true, "apps_results": true,
		"plugins_results": true, "transcript_segments": true, "people": true,
	}
	actual := make(map[string]bool, len(body))
	for name := range body {
		actual[name] = true
	}
	if !maps.Equal(actual, expected) {
		t.Errorf("share field set = %v, want %v", actual, expected)
	}
}

func TestHomeRevealFilter(t *testing.T) {
	t.Parallel()
	for _, q := range []url.Values{{"statuses": {"processing,completed"}}, {"start_date": {"2026-01-01"}}} {
		f, err := decodeFilter(true)(apix.Input{Query: func(k string) []string { return q[k] }})
		if err != nil || !f.HideHome {
			t.Errorf("home %v %+v %v", q, f, err)
		}
	}
}

func TestCountAndNoiseBoundaries(t *testing.T) {
	t.Parallel()
	q := url.Values{}
	in := apix.Input{Query: func(key string) []string { return q[key] }}
	for _, status := range []string{"", "completed"} {
		q.Set("statuses", status)
		f, issue := decodeFilter(false)(in)
		if issue != nil || f.HideHome != (status == "") {
			t.Errorf("count status %q: %+v %v", status, f, issue)
		}
	}
	q.Set("start_date", "2026-01-01")
	q.Set("end_date", "2026-02-01")
	if _, issue := decodeNoise(in); issue != nil {
		t.Errorf("31 days rejected: %v", issue)
	}
	q.Set("end_date", "2026-02-01T00:00:01Z")
	if _, issue := decodeNoise(in); issue == nil || issue.Status != 400 {
		t.Errorf("oversize window: %v", issue)
	}
}

func TestFilterBoundsAndPrecedence(t *testing.T) {
	t.Parallel()
	q := url.Values{}
	in := apix.Input{Query: func(k string) []string { return q[k] }}
	for _, list := range []bool{true, false} {
		for _, key := range []string{"statuses", "sources"} {
			q.Set("statuses", "completed")
			q.Set("sources", "omi")
			q.Set(key, strings.Repeat("x,", 19)+"x")
			if _, err := decodeFilter(list)(in); err != nil {
				t.Fatal(err)
			}
			q.Set(key, q.Get(key)+",x")
			if _, err := decodeFilter(list)(in); err == nil || err.Status != 400 || err.Detail != key+" accepts at most 20 values" {
				t.Fatalf("list=%t %s: %v", list, key, err)
			}
		}
		q.Set("statuses", "completed,processing")
		want := "sources accepts at most 20 values"
		if list {
			want = "multiple sources cannot be combined with multiple statuses"
		}
		if _, err := decodeFilter(list)(in); err == nil || err.Detail != want {
			t.Errorf("list=%t: %v", list, err)
		}
	}
}

func TestStructuredArrays(t *testing.T) {
	t.Parallel()
	row := Detail{
		Sections:    []any{map[string]any{"heading": "Summary", "body_markdown": "Notes"}},
		Events:      []any{map[string]any{"title": "Call", "start": "2026-01-02T12:00:00Z"}},
		ActionItems: []any{map[string]any{"description": "Follow up"}},
	}
	locked := row
	locked.Locked = true
	for _, tc := range []struct {
		row                       Detail
		sections, events, actions []any
	}{
		{row, row.Sections, row.Events, row.ActionItems},
		{locked, row.Sections, []any{}, []any{}},
		{Detail{}, []any{}, []any{}, []any{}},
	} {
		note, ok := Render(tc.row)["structured"].(map[string]any)
		if !ok {
			t.Fatal("missing structured note")
		}
		for key, want := range map[string][]any{"sections": tc.sections, "events": tc.events, "action_items": tc.actions} {
			got, err := json.Marshal(note[key])
			expected, marshalErr := json.Marshal(want)
			if err != nil || marshalErr != nil || string(got) != string(expected) {
				t.Errorf("%v %s = %s, want %s (%v, %v)", tc.row.ID, key, got, expected, err, marshalErr)
			}
		}
	}
}

func TestNoiseRequiresBothDates(t *testing.T) {
	t.Parallel()
	_, issue := decodeNoise(apix.Input{Query: func(string) []string { return nil }})
	if issue == nil || issue.Status != 422 {
		t.Fatalf("expected validation error: %v", issue)
	}
	got, err := json.Marshal(issue.Detail)
	if err != nil || string(got) != `[{"type":"missing","loc":["query","start_date"],"msg":"Field required","input":null},{"type":"missing","loc":["query","end_date"],"msg":"Field required","input":null}]` {
		t.Fatalf("detail = %s, %v", got, err)
	}
}

// Detail can recover paid locks, so the read-only manifest excludes it.
func TestLockedConversationPaymentDetail(t *testing.T) {
	t.Parallel()
	var got *apix.Error
	ok := errors.As(responseError(ErrLocked), &got)
	if !ok || got.Status != http.StatusPaymentRequired || got.Detail != "A paid plan is required to access this conversation." {
		t.Fatalf("locked response = %+v", got)
	}
}

// The list decode is get_conversations' parameter handling: Python's statuses default and
// split, the raw cursor and headers, and the forms Go leaves on Python, marked for the store
// to count.
func TestListDecode(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		query, unsupported string
		status             int
		statuses           []string
		hideHome           bool
	}{
		{query: "", statuses: []string{"processing", "completed"}, hideHome: true},
		{query: "statuses=", statuses: []string{"processing", "completed"}, hideHome: true},
		{query: "statuses=completed,%20processing,", statuses: []string{"completed", " processing", ""}},
		{query: "statuses=processing,completed&sources=,", statuses: []string{"processing", "completed"}},
		{query: "start_date=2026-12-05T00:00:00Z", statuses: []string{"processing", "completed"}, hideHome: true},
		{query: "limit=0", unsupported: ReasonQueryInvalid},
		{query: "include_discarded=maybe", unsupported: ReasonQueryInvalid},
		{query: "start_date=yesterday", unsupported: ReasonQueryInvalid},
		{query: "start_date=2026-12-05T00:00:00%2B05:30", unsupported: ReasonDateOffset},
		{query: "start_date=2026-12-09T00:00:00Z&end_date=2026-12-08T00:00:00Z", status: 400},
		{query: "sources=omi,friend&statuses=processing,completed", status: 400},
	} {
		values, err := url.ParseQuery(tc.query)
		if err != nil {
			t.Fatal(err)
		}
		f, refused := decodeList(apix.Input{
			Query:  func(k string) []string { return values[k] },
			Header: func(k string) string { return map[string]string{homeModeHeader: "auto", platformHeader: "ios"}[k] },
		})
		switch {
		case tc.status != 0:
			if refused == nil || refused.Status != tc.status {
				t.Errorf("%s: %+v, want %d", tc.query, refused, tc.status)
			}
		case refused != nil || f.Unsupported != tc.unsupported:
			t.Errorf("%s: refused %+v, unsupported %q", tc.query, refused, f.Unsupported)
		case tc.unsupported == "" && (!slices.Equal(f.Statuses, tc.statuses) || f.HideHome != tc.hideHome || f.HomeMode != "auto" || f.Platform != "ios"):
			t.Errorf("%s: filter %+v", tc.query, f)
		}
	}
}

// Timestamps render as Pydantic does: six microsecond digits, or none at a whole microsecond-free second.
func TestWireTimeMatchesPydantic(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		nanos int
		want  string
	}{
		{0, "2026-03-01T09:30:15Z"},
		{999, "2026-03-01T09:30:15Z"},
		{120000000, "2026-03-01T09:30:15.120000Z"},
		{123456789, "2026-03-01T09:30:15.123456Z"},
	} {
		stamp := time.Date(2026, 3, 1, 9, 30, 15, tc.nanos, time.UTC)
		if got := Render(Detail{CreatedAt: stamp, UpdatedAt: stamp})["updated_at"]; got != tc.want {
			t.Errorf("%d: %v", tc.nanos, got)
		}
	}
}
