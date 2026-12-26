package main

import (
	"net/http"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

const sampleReconnect = "v=1;c=bluetooth;q=1000;a=10;i=wifi>cellular;h=unknown;b=0;n=1;w=3000;k=100;d=500"

func TestReconnectHeader(t *testing.T) {
	if parseReconnect(nil) != nil {
		t.Fatal("absent")
	}
	r := censusRequest(t)
	r.Header.Set("X-Omi-Reconnect", sampleReconnect)
	got := parseReconnect(r.Header)
	if got == nil || got.cause != "bluetooth" || got.serverAge != "1000" || got.audioAge != "10" || got.opened != "wifi" || got.closed != "cellular" || got.changeAge != "unknown" || got.failedDial != 500 {
		t.Fatalf("%+v", got)
	}
	r.Header.Add("X-Omi-Reconnect", sampleReconnect)
	if parseReconnect(r.Header) != nil {
		t.Fatal("duplicate")
	}
	for _, bad := range []string{"", sampleReconnect + ";x=1", strings.Repeat("x", 129), "v=2" + sampleReconnect[3:],
		strings.Replace(sampleReconnect, "wifi", "private", 1), strings.Replace(sampleReconnect, "bluetooth", "unknown", 1),
		strings.Replace(sampleReconnect, "a=10", "a=-1", 1), strings.Replace(sampleReconnect, "unknown", "3600001", 1),
		strings.Replace(sampleReconnect, "n=1", "n=1000", 1), strings.Replace(sampleReconnect, "d=500", "d=3001", 1)} {
		r.Header.Set("X-Omi-Reconnect", bad)
		if parseReconnect(r.Header) != nil {
			t.Fatal(bad)
		}
		if _, ok := directQuery(r); !ok {
			t.Fatal("batch admission changed")
		}
	}
	r.Header.Set("X-Omi-Reconnect", "v=1;c=local;q=unknown;a=unknown;i=unknown>none;h=3600000;b=unknown;n=999;w=3600000;k=3600000;d=3600000")
	if got := parseReconnect(r.Header); got == nil || got.audioAge != "unknown" || got.serverAge != "unknown" {
		t.Fatal(got)
	}
}

func TestReconnectMetrics(t *testing.T) {
	reg := prometheus.NewRegistry()
	s := server{reconnect: newReconnectMetrics(reg)}
	h := http.Header{}
	h.Set("X-App-Platform", "ios")
	s.observeReconnect(h)
	h.Set("X-Omi-Reconnect", sampleReconnect)
	s.observeReconnect(h)
	h.Set("X-App-Platform", "other")
	s.observeReconnect(h)
	families, err := reg.Gather()
	if err != nil || len(families) != 2 || s.reconnect.reports.Load() != 1 {
		t.Fatalf("gather %v families %d", err, len(families))
	}
	for _, f := range families {
		m := f.Metric[0]
		switch f.GetName() {
		case "omi_listend_reconnect_seconds":
			if m.Histogram.GetSampleCount() != 1 || m.Histogram.GetSampleSum() != 3.1 {
				t.Fatal(m)
			}
		case "omi_listend_reconnect_failed_tries_total":
			if m.Counter.GetValue() != 1 {
				t.Fatal(m)
			}
		}
	}
}
