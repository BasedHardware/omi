package userdatawritestore

import (
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestConcurrentImportDays(t *testing.T) {
	reg := prometheus.NewRegistry()
	m, err := NewImportMetrics(reg)
	if err != nil {
		t.Fatal(err)
	}
	day := time.Date(2026, 1, 1, 23, 59, 0, 0, time.UTC)
	var wg sync.WaitGroup
	for i := range 200 {
		wg.Go(func() {
			m.record("first", day, command{Items: make([]doc, 3), Build: strconv.Itoa(1000 + i)})
		})
	}
	wg.Wait()
	m.record("first", day.Add(time.Minute), command{Items: make([]doc, 5)})
	m.record("second", day, command{Items: make([]doc, 10)})
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	if len(families) != 2 {
		t.Fatalf("got %d metric families", len(families))
	}
	for _, f := range families {
		if f.GetName() == "omi_product_event_total" {
			if len(f.Metric) != 129 {
				t.Errorf("got %d builds, want 128 and unknown", len(f.Metric))
			}
			continue
		}
		for _, sample := range f.Metric {
			want := 1.0
			for _, label := range sample.Label {
				if label.GetName() == "threshold" {
					switch label.GetValue() {
					case "5":
						want = 3
					case "10":
						want = 2
					}
				}
			}
			if sample.GetCounter().GetValue() != want {
				t.Errorf("got %v, want %g crossings", sample, want)
			}
		}
	}
}

func TestImportMetricsReuse(t *testing.T) {
	reg := prometheus.NewRegistry()
	first, err := NewImportMetrics(reg)
	if err != nil {
		t.Fatal(err)
	}
	second, err := NewImportMetrics(reg)
	if err != nil {
		t.Fatal(err)
	}
	if first.events != second.events || first.crossings != second.crossings {
		t.Fatal("expected the registered counters")
	}
}
