package main

import (
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestEmptyReplyLengthsAboveSendingFloor(t *testing.T) {
	t.Parallel()
	reg := prometheus.NewRegistry()
	observe := emptyReplyLengths(reg)
	observe(session.GPU, 0, false)
	for _, first := range []session.Route{session.Soniox, session.Modulate} {
		second := session.Modulate
		if first == session.Modulate {
			second = session.Soniox
		}
		for result, ms := range map[string]float64{"missing_or_zero": 0, "too_short": 9400, "ok": 9500} {
			f := newHandoverFixture(t)
			f.gpu.observeEmpty = observe
			f.admitVendor(first) // Six seconds of speech in a ten-second clip.
			before := emptyCount(t, reg, first, result)
			f.fail(first, quietVendor{ms: ms})
			if emptyCount(t, reg, first, result) != before+1 {
				t.Fatal("wrong provider or duration bucket", first, result)
			}
			f.want(session.Pending, second)
			f.fail(second, quietVendor{ms: ms})
			f.want(session.Failed, second)
		}
	}
	f := newHandoverFixture(t)
	f.gpu.observeEmpty = observe
	f.admitVendor(session.Modulate)
	f.fail(session.Modulate, refusingVendor{})
	if !f.vendor(session.Soniox, &countingVendor{words: heardWords()}) {
		t.Fatal("missing word reply")
	}
	families, err := reg.Gather()
	if err != nil || len(families) != 1 || len(families[0].Metric) != 6 {
		t.Fatal("unexpected label set", err)
	}
	for _, m := range families[0].Metric {
		if len(m.Label) != 2 || m.GetCounter().GetValue() != 2 {
			t.Fatal("expected one first and one second empty per bucket", m)
		}
	}
}

func emptyCount(t *testing.T, reg *prometheus.Registry, provider session.Route, result string) float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil || len(families) != 1 {
		t.Fatal("missing counter", err)
	}
	for _, m := range families[0].Metric {
		if len(m.Label) == 2 && m.Label[0].GetValue() == string(provider) && m.Label[1].GetValue() == result {
			return m.GetCounter().GetValue()
		}
	}
	t.Fatal("missing series", provider, result)
	return 0
}
