package main

import (
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/prometheus/client_golang/prometheus"
)

const sampleReconnect = "v=1;g=1;c=silence;q=24000;b=0;n=2;w=3000;k=100;d=500"

func TestReconnectHeader(t *testing.T) {
	if parseReconnect(nil) != nil {
		t.Fatal("absent")
	}
	for _, bad := range []string{"", sampleReconnect + ";x=1", "v=2" + sampleReconnect[3:], strings.Repeat("a", 97), strings.Replace(sampleReconnect, "24000", "9999999", 1), strings.Replace(sampleReconnect, "silence", "unknown", 1)} {
		h := http.Header{}
		h.Set("X-Omi-Reconnect", bad)
		if parseReconnect(h) != nil {
			t.Fatal(bad)
		}
	}
	r := censusRequest(t)
	r.Header.Set("X-Omi-Reconnect", sampleReconnect)
	if _, ok := directQuery(r); !ok {
		t.Fatal("batch admission changed")
	}
	for _, h := range []http.Header{r.Header, upstreamHeaders(r.Header)} {
		got := parseReconnect(h)
		if got == nil || got.failures != 2 || got.estimate != 27.1 {
			t.Fatalf("%+v", got)
		}
	}
	r.Header.Add("X-Omi-Reconnect", sampleReconnect)
	if parseReconnect(r.Header) != nil {
		t.Fatal("duplicate")
	}
}

func TestReconnectAgeAndGap(t *testing.T) {
	for _, tc := range []struct {
		sec int
		age string
	}{{4, "under5"}, {5, "5to15"}, {15, "5to15"}, {16, "over15"}} {
		reg := prometheus.NewRegistry()
		now := time.Unix(200, 0)
		s := server{wall: clock.Fixed{T: now}, reconnect: newReconnectMetrics(reg)}
		r := censusRequest(t)
		p := s.observePhone(r, nil).(*observedPhone)
		p.audio(now.Add(-time.Duration(tc.sec) * time.Second))
		p.finish(4024)
		p.finish(4024)
		r.Header.Set("X-Omi-Reconnect", sampleReconnect)
		next := s.observePhone(r, nil).(*observedPhone)
		next.audio(now.Add(time.Second))
		next.audio(now.Add(2 * time.Second))
		families, err := reg.Gather()
		if err != nil || len(families) != 3 {
			t.Fatalf("gather %v, families %d", err, len(families))
		}
		for _, f := range families {
			m := f.Metric[0]
			switch f.GetName() {
			case "omi_listend_silence_close_total":
				if m.Counter.GetValue() != 1 || m.Label[0].GetValue() != tc.age {
					t.Fatal(m)
				}
			case "omi_listend_reconnect_seconds":
				if m.Histogram.GetSampleCount() != 1 || m.Histogram.GetSampleSum() != float64(tc.sec+1) {
					t.Fatal(m)
				}
			case "omi_listend_reconnect_failed_tries_total":
				if m.Counter.GetValue() != 2 {
					t.Fatal(m)
				}
			}
		}
	}
}
