package rules

import (
	"slices"
	"strings"
	"testing"
	"time"
)

func stamp() time.Time { return time.Date(2026, 12, 10, 21, 38, 49, 123456000, time.UTC) }

func validFields() map[string]any {
	return map[string]any{"name": "Work", "created_at": stamp(), "updated_at": stamp()}
}

func TestFromStoredAcceptsWhatTheWireModelAccepts(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		change  func(map[string]any)
		invalid []string
		check   func(Folder) bool
	}{
		{"absent optional fields take the model defaults", func(map[string]any) {}, nil, func(f Folder) bool {
			return f.Color == DefaultColor && f.Icon == WireDefaultIcon && f.Order == 0 && !f.IsDefault &&
				!f.IsSystem && f.Description == nil && f.CategoryMapping == nil && f.ConversationCount == 0
		}},
		{"a document without a name is unservable", func(m map[string]any) { delete(m, "name") }, []string{"name"}, nil},
		{"an empty name is unservable", func(m map[string]any) { m["name"] = "" }, []string{"name"}, nil},
		{"a name of 100 characters counts characters, not bytes", func(m map[string]any) { m["name"] = strings.Repeat("é", 100) }, nil, nil},
		{"a name of 101 characters is unservable", func(m map[string]any) { m["name"] = strings.Repeat("a", 101) }, []string{"name"}, nil},
		{"a null description is no description", func(m map[string]any) { m["description"] = nil }, nil, nil},
		{"a description over 500 characters is unservable", func(m map[string]any) { m["description"] = strings.Repeat("a", 501) }, []string{"description"}, nil},
		{"a null colour is unservable", func(m map[string]any) { m["color"] = nil }, []string{"color"}, nil},
		{"a missing timestamp is unservable", func(m map[string]any) { delete(m, "updated_at") }, []string{"updated_at"}, nil},
		{"a timestamp stored as text is unservable", func(m map[string]any) { m["created_at"] = "2026-12-10" }, []string{"created_at"}, nil},
		{"a whole float order is an integer", func(m map[string]any) { m["order"] = 3.0 }, nil, func(f Folder) bool { return f.Order == 3 }},
		{"a fractional order is unservable", func(m map[string]any) { m["order"] = 3.5 }, []string{"order"}, nil},
		{"a null order is unservable", func(m map[string]any) { m["order"] = nil }, []string{"order"}, nil},
		{"a decimal string count is an integer", func(m map[string]any) { m["conversation_count"] = "7" }, nil, func(f Folder) bool { return f.ConversationCount == 7 }},
		{"a flag stored as 1 is true", func(m map[string]any) { m["is_system"] = int64(1) }, nil, func(f Folder) bool { return f.IsSystem }},
		{"a flag stored as 2 is unservable", func(m map[string]any) { m["is_default"] = int64(2) }, []string{"is_default"}, nil},
		{"every bad field is named", func(m map[string]any) { m["icon"] = int64(1); m["category_mapping"] = true }, []string{"icon", "category_mapping"}, nil},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			fields := validFields()
			tc.change(fields)
			folder, invalid := FromStored("f1", fields)
			if !slices.Equal(invalid, tc.invalid) {
				t.Fatalf("invalid = %v, want %v", invalid, tc.invalid)
			}
			if tc.check != nil && !tc.check(folder) {
				t.Fatalf("unexpected folder %+v", folder)
			}
		})
	}
}

func TestTruthyIsPythonTruthiness(t *testing.T) {
	t.Parallel()
	for _, falsy := range []any{nil, false, int64(0), 0.0, "", []any{}, map[string]any{}} {
		if Truthy(falsy) {
			t.Errorf("%#v must be falsy", falsy)
		}
	}
	for _, truthy := range []any{true, int64(2), 0.5, "false", []any{nil}, map[string]any{"a": nil}, stamp()} {
		if !Truthy(truthy) {
			t.Errorf("%#v must be truthy", truthy)
		}
	}
}

func TestWireTimeIsUTCWithMicrosecondsOnlyWhenNonZero(t *testing.T) {
	t.Parallel()
	cases := map[string]time.Time{
		"2026-12-10T21:38:49.123456Z": stamp(),
		"2026-12-10T21:38:49Z":        time.Date(2026, 12, 10, 21, 38, 49, 0, time.UTC),
		"2026-12-10T21:38:49.000120Z": time.Date(2026, 12, 10, 21, 38, 49, 120999, time.UTC),
		"2026-12-10T20:38:49.500000Z": time.Date(2026, 12, 10, 21, 38, 49, 500000000, time.FixedZone("x", 3600)),
	}
	for want, at := range cases {
		if got := WireTime(at); got != want {
			t.Errorf("WireTime = %q, want %q", got, want)
		}
	}
}
