package chatsessionstore

import (
	"strconv"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
)

func TestDailyChatThresholds(t *testing.T) {
	s := new(Store)
	reg := prometheus.NewRegistry()
	if err := s.RegisterChatMetrics(reg); err != nil {
		t.Fatal(err)
	}
	start := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	for day := range 2 {
		for i := range 501 {
			s.metrics.record(chatsessions.SaveRequest{Build: strconv.Itoa(i)}, "owner", start.AddDate(0, 0, day), nil)
		}
		families, err := reg.Gather()
		if err != nil {
			t.Fatal(err)
		}
		if len(families) != 2 || len(families[0].Metric) != 129 || len(families[1].Metric) != 7 {
			t.Fatal("unexpected chat metric cardinality")
		}
		for _, m := range families[1].Metric {
			if got := m.GetCounter().GetValue(); got != float64(day+1) {
				t.Errorf("day %d got %f", day, got)
			}
		}
	}
}
