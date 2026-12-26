package edgestore

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestCategoriesReadsEveryTrendsDocumentWithPythonsFields(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	seed := map[string]map[string]any{
		"a": {"id": "a", "category": "ceo", "type": "best", "created_at": time.Date(2024, 5, 1, 12, 0, 0, 250000000, time.UTC)},
		"b": {"category": "company", "type": "worst", "extra": "never returned"},
		"c": {"id": 7, "category": "sports"},
	}
	for id, fields := range seed {
		if _, err := bench.Raw.Collection(trendsCollection).Doc(id).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	got, err := NewTrends(bench.Store, nil, clock.System{}).categories(t.Context())
	if err != nil {
		t.Fatalf("Categories: %v", err)
	}
	want := []rules.TrendCategory{
		{ID: "a", Category: "ceo", Type: "best", CreatedAt: "2024-05-01T12:00:00.250000Z"},
		{Category: "company", Type: "worst"},
		{Category: "sports"},
	}
	if len(got) != len(want) {
		t.Fatalf("Categories = %+v, want %+v", got, want)
	}
	for i := range want {
		if got[i] != want[i] {
			t.Errorf("category %d = %+v, want %+v (an id that is not a string is no id)", i, got[i], want[i])
		}
	}
}

func TestTopicsFailsWithoutAChildScanner(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	_, err := NewTrends(bench.Store, nil, clock.System{}).topics(t.Context(), "a")
	if !errors.Is(err, ErrNoChildScan) {
		t.Fatalf("Topics error = %v, want ErrNoChildScan", err)
	}
}

func TestTopicsReadsTheRequestedCategoryChildren(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	for category, topic := range map[string]string{"selected": "Timing", "other": "Different topic"} {
		ref := bench.Raw.Collection(trendsCollection).Doc(category).Collection(topicsCollection).Doc("topic-1")
		if _, err := ref.Set(t.Context(), map[string]any{
			"id": "topic-1", "topic": topic, "memory_ids": []string{"m1", "m2"},
		}); err != nil {
			t.Fatal(err)
		}
	}
	got, err := NewTrends(bench.Store, bench.Store, clock.System{}).topics(t.Context(), "selected")
	want := rules.TrendTopic{ID: "topic-1", Topic: "Timing", Memories: 2}
	if err != nil || len(got) != 1 || got[0] != want {
		t.Fatalf("Topics = %+v, %v; want %+v", got, err, want)
	}
}

func TestMentionsCountsAsPythonLenDoes(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		value any
		want  int
	}{
		"a list is its length":                         {[]any{"m1", "m2", "m3"}, 3},
		"a missing field is zero":                      {nil, 0},
		"an empty list is zero":                        {[]any{}, 0},
		"a value that has no length is zero, not fail": {int64(4), 0},
	}
	for name, c := range cases {
		if got := mentions(c.value); got != c.want {
			t.Errorf("%s: mentions = %d, want %d", name, got, c.want)
		}
	}
}

func TestMetricsExposesTheRegistryInTheTextFormat(t *testing.T) {
	t.Parallel()
	registry := prometheus.NewRegistry()
	counter := prometheus.NewCounter(prometheus.CounterOpts{Name: "edge_exposition_test_total", Help: "A test counter."})
	registry.MustRegister(counter)
	counter.Add(3)
	contentType, body, err := NewMetrics(registry).Expose(t.Context(), apitest.CallForTest(t, ""))
	if err != nil {
		t.Fatalf("Expose: %v", err)
	}
	if !strings.HasPrefix(contentType, "text/plain; version=0.0.4") || !strings.Contains(string(body), "edge_exposition_test_total 3\n") {
		t.Fatalf("exposition = %q\n%s", contentType, body)
	}
}

func TestMetricsWithoutARegistryFailsAndNeverServesAnEmptyPage(t *testing.T) {
	t.Parallel()
	contentType, body, err := NewMetrics(nil).Expose(t.Context(), apitest.CallForTest(t, ""))
	if !errors.Is(err, ErrNoRegistry) || contentType != "" || body != nil {
		t.Fatalf("Expose = %q, %q, %v; want ErrNoRegistry and nothing else", contentType, body, err)
	}
}
