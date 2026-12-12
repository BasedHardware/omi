package rules

import (
	"testing"
	"time"
)

func TestValidTopicIsExactlyPythonsValidItems(t *testing.T) {
	t.Parallel()
	items := readVectors[[]string](t, "trend_items.json")
	if len(items) != 172 {
		t.Fatalf("vector has %d items, expected 172: regenerate and update trend_items.go together", len(items))
	}
	for _, item := range items {
		if !ValidTopic(item) {
			t.Errorf("ValidTopic(%q) = false, Python lists it", item)
		}
	}
	for _, other := range []string{"", "elon musk", "Omi", "Microsoft "} {
		if ValidTopic(other) {
			t.Errorf("ValidTopic(%q) = true, Python does not list it", other)
		}
	}
}

func TestKeepCategoryRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name string
		c    TrendCategory
		want bool
	}{
		{"a known category with an id is returned", TrendCategory{ID: "abc", Category: "ceo"}, true},
		{"an unknown category is dropped", TrendCategory{ID: "abc", Category: "sports"}, false},
		{"a category with no id field is skipped", TrendCategory{Category: "company"}, false},
		{"an id that cannot name a document is skipped", TrendCategory{ID: "a/b", Category: "company"}, false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := KeepCategory(c.c); got != c.want {
				t.Fatalf("KeepCategory(%+v) = %v, want %v", c.c, got, c.want)
			}
		})
	}
}

func TestShapeTopicsOrdersByMentionsAndDropsUnknownTopics(t *testing.T) {
	t.Parallel()
	got := ShapeTopics([]TrendTopic{
		{ID: "1", Topic: "Apple", Memories: 2},
		{ID: "2", Topic: "not a listed item", Memories: 99},
		{ID: "3", Topic: "Tesla", Memories: 5},
		{ID: "4", Topic: "Nvidia", Memories: 2},
		{ID: "5", Topic: "", Memories: 1},
		{ID: "6", Topic: "Amazon"},
	})
	want := []string{"3", "1", "4", "6"}
	if len(got) != len(want) {
		t.Fatalf("ShapeTopics kept %d topics, want %d: %+v", len(got), len(want), got)
	}
	for i, topic := range got {
		if topic.ID != want[i] {
			t.Errorf("position %d is topic %s, want %s (most mentions first, stored order among equals)", i, topic.ID, want[i])
		}
	}
}

func TestPyISOTimeFormatsAsPythonIsoformat(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name   string
		at     time.Time
		suffix string
		want   string
	}{
		{"a whole second has no fraction", time.Date(2026, 12, 10, 22, 0, 0, 0, time.UTC), "Z", "2026-12-10T22:00:00Z"},
		{"a fraction is six digits", time.Date(2026, 12, 10, 22, 0, 0, 1_500_000, time.UTC), "Z", "2026-12-10T22:00:00.001500Z"},
		{"nanoseconds are truncated to microseconds", time.Date(2026, 1, 2, 3, 4, 5, 999_999_999, time.UTC), "+00:00", "2026-01-02T03:04:05.999999+00:00"},
		{"another zone is converted to UTC", time.Date(2026, 1, 2, 3, 4, 5, 0, time.FixedZone("x", 3600)), "+00:00", "2026-01-02T02:04:05+00:00"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			if got := PyISOTime(c.at, c.suffix); got != c.want {
				t.Fatalf("PyISOTime = %q, want %q", got, c.want)
			}
		})
	}
}
