package conversations

import (
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"net/url"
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
	query, refused := decodeDetail(apix.Input{
		Path: func(string) string { return "note" }, Query: func(key string) []string { return url.Values{"include_discarded": {"false"}}[key] },
		Header: func(string) string { return "" },
	})
	if refused == nil || refused.Status != http.StatusServiceUnavailable {
		t.Fatalf("a detail read outside the served shapes decoded as %+v, %v", query, refused)
	}
	for raw, want := range map[string]bool{
		"status_poll=1&include_discarded=false":    true,
		"status_poll=1&status_poll=1":              false,
		"status_poll=0&source=omi":                 false,
		"source=omi":                               true,
		"status_poll=1&include_translations=false": false,
		"source=omi&translation_cursor=x":          false,
	} {
		values, err := url.ParseQuery(raw)
		if err != nil {
			t.Fatal(err)
		}
		query, refused := decodeDetail(apix.Input{
			Path: func(string) string { return "note" }, Query: func(key string) []string { return values[key] },
			Header: func(string) string { return "" },
		})
		if (refused == nil) != want {
			t.Errorf("%s: served = %v, want %v", raw, refused == nil, want)
		}
		if want && raw == "status_poll=1&include_discarded=false" &&
			(query.ID != "note" || !query.StatusPoll || query.IncludeDiscarded == nil || *query.IncludeDiscarded) {
			t.Errorf("decoded %+v", query)
		}
	}
	explicit := url.Values{"source": {"omi"}}
	if _, refused := decodeDetail(apix.Input{
		Path: func(string) string { return "note" }, Query: func(key string) []string { return explicit[key] },
		Header: func(name string) string { return map[string]string{recordingDetailHeader: "1"}[name] },
	}); refused == nil {
		t.Error("an explicit open without a status poll was served")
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

// Only the capture poll reaches the list reader; every other shape stays on Python.
func TestCapturePollGate(t *testing.T) {
	t.Parallel()
	poll := "include_discarded=false&limit=1&offset=0&statuses=in_progress"
	for _, tc := range []struct {
		query  string
		header string
		served bool
	}{
		{query: poll, served: true},
		{query: "limit=1&statuses=in_progress", served: true},
		{query: poll + "&unknown=1", served: true},
		{query: poll, header: homeModeHeader},
		{query: poll, header: listTranscriptHeader},
		{query: "include_discarded=true&limit=1&offset=0&statuses=in_progress"},
		{query: "include_discarded=false&limit=2&offset=0&statuses=in_progress"},
		{query: "include_discarded=false&limit=1&offset=1&statuses=in_progress"},
		{query: "include_discarded=false&limit=1&offset=0&statuses=in_progress,processing"},
		{query: "include_discarded=false&limit=1&offset=0&statuses="},
		{query: "limit=1&limit=1&statuses=in_progress"},
		{query: "limit=1"},
		{query: poll + "&cursor=abc"},
		{query: poll + "&sources=omi"},
		{query: poll + "&start_date=2026-01-01"},
		{query: poll + "&end_date=2026-01-01"},
		{query: poll + "&folder_id=work"},
		{query: poll + "&starred=false"},
	} {
		values, err := url.ParseQuery(tc.query)
		if err != nil {
			t.Fatal(err)
		}
		f, refused := decodeCapturePoll(apix.Input{
			Query:  func(k string) []string { return values[k] },
			Header: func(k string) string { return map[bool]string{true: "auto"}[k == tc.header] },
		})
		if tc.served != (refused == nil) || refused != nil && (refused.Status != 503 || refused.Reason != unavailable) {
			t.Errorf("%s %s: refused %v", tc.query, tc.header, refused)
		}
		if tc.served && (f.Limit != 1 || f.Offset != 0 || f.IncludeDiscarded || f.HideHome || len(f.Statuses) != 1 || f.Statuses[0] != "in_progress") {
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
