package productevents

import (
	"strconv"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

// Two units on one registry share one counter and one build cap, as Python's module does.
func TestOneCounterPerRegistry(t *testing.T) {
	reg := prometheus.NewRegistry()
	a, err := For(reg)
	if err != nil {
		t.Fatal(err)
	}
	b, err := For(reg)
	if err != nil || a != b {
		t.Fatalf("second unit got %p, %v", b, err)
	}
	for i := range maxBuilds + 5 {
		a.Inc("chat_message_sent", "web", strconv.Itoa(i), "ok", "none", "none")
	}
	b.Inc("app_enabled", "web", "9999", "none", "none", "enable")
	families, err := reg.Gather()
	if err != nil || len(families) != 1 {
		t.Fatalf("families %d, %v", len(families), err)
	}
	unknown := 0
	for _, m := range families[0].GetMetric() {
		for _, l := range m.GetLabel() {
			if l.GetName() == "app_build" && l.GetValue() == "unknown" {
				unknown++
			}
		}
	}
	if n := len(families[0].GetMetric()); n != maxBuilds+2 || unknown != 2 {
		t.Fatalf("%d series, %d unknown builds", n, unknown)
	}
	var none *Counter
	none.Inc("x", "x", "x", "x", "x", "x")
}
