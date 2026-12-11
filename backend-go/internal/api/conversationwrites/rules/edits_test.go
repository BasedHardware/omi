package rules

import (
	"encoding/json"
	"errors"
	"testing"
	"time"
)

func TestValidity(t *testing.T) {
	for _, tc := range []struct {
		name               string
		row                map[string]any
		missing, tombstone bool
		want               error
	}{
		{name: "missing", missing: true, want: ErrMissing},
		{name: "tombstone beats lock", row: map[string]any{"is_locked": true}, tombstone: true, want: ErrMissing},
		{name: "soft deleted", row: map[string]any{"deleted": true}, want: ErrMissing},
		{name: "recording flag", row: map[string]any{"recording": true}, want: ErrMissing},
		{name: "recording status", row: map[string]any{"status": "recording", "is_locked": true}, want: ErrMissing},
		{name: "eligible for heal check", row: map[string]any{"is_locked": true}, want: ErrLocked},
		{name: "processing deferred skips heal", row: map[string]any{"is_locked": true, "processing_deferred": true}, want: ErrDeferred},
		{name: "discarded is editable", row: map[string]any{"discarded": true}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := Valid(tc.row, !tc.missing, tc.tombstone); !errors.Is(got, tc.want) {
				t.Fatalf("got %v, want %v", got, tc.want)
			}
		})
	}
}

func TestRevisionMatchesWirePrecision(t *testing.T) {
	base := time.Unix(100, 123000)
	for _, tc := range []struct {
		delta time.Duration
		want  bool
	}{
		{-time.Nanosecond, false}, {0, true}, {999 * time.Nanosecond, true}, {time.Microsecond, false},
	} {
		if got := RevisionMatches(base, base.Add(tc.delta)); got != tc.want {
			t.Errorf("delta %v: got %v", tc.delta, got)
		}
	}
}

func TestEditRules(t *testing.T) {
	now := time.Unix(100, 0)
	row := map[string]any{"v3_native_manual_notes_visibility": "visible"}
	for _, tc := range []struct {
		name      string
		got, want any
	}{
		{"title", Title("new"), map[string]any{"structured.title": "new", "user_title": "new", "summary_due_at": nil}},
		{"starred", Starred(false), map[string]any{"starred": false}},
		{"shared", Visibility("shared"), true},
		{"unknown visibility", Visibility("other"), false},
		{"blank overview clears native projection", Overview(row, " \t", now), map[string]any{
			"structured.overview": " \t", "updated_at": now, "v3_native_manual_notes_visibility": nil,
			"v3_notes_written": false, "summary_covers_through": nil}},
		{"nonblank overview keeps native projection", Overview(row, "note", now), map[string]any{"structured.overview": "note", "updated_at": now}},
		{"events skip out of bounds and last update wins", Events([]any{map[string]any{"created": true, "title": "event"}},
			[]int{-1, 0, 5, 0}, []bool{true, true, true, false}), []any{map[string]any{"created": false, "title": "event"}}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if !sameJSON(t, tc.got, tc.want) {
				t.Fatalf("got %#v, want %#v", tc.got, tc.want)
			}
		})
	}
}

func TestAppSummaryRequiresExactlyOneMatch(t *testing.T) {
	for _, tc := range []struct {
		name string
		ids  []string
		want error
	}{
		{"missing", []string{"other"}, ErrAppMissing},
		{"ambiguous", []string{"app", "app"}, ErrAppAmbiguous},
		{"unique", []string{"app", "other"}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			var rows []any
			for _, id := range tc.ids {
				rows = append(rows, map[string]any{"app_id": id, "content": "old", "extra": true})
			}
			updated, err := AppSummary(rows, "app", "new")
			if !errors.Is(err, tc.want) {
				t.Fatalf("got %v, want %v", err, tc.want)
			}
			if err == nil && (!sameJSON(t, updated[0], map[string]any{"app_id": "app", "content": "new", "extra": true}) ||
				!sameJSON(t, updated[1], map[string]any{"app_id": "other", "content": "old", "extra": true})) {
				t.Fatalf("updated array %#v", updated)
			}
		})
	}
}

func sameJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	return string(left) == string(right)
}
