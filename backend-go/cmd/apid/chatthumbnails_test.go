package main

import (
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

// TestChatThumbnailRefusalSeriesAtZero pins the unsigned-thumbnail refusal counter to the
// registry from startup, at 0, so an alert on it never waits for a first refusal to exist.
func TestChatThumbnailRefusalSeriesAtZero(t *testing.T) {
	b := &batch{metrics: prometheus.NewRegistry()}
	if _, err := b.chats(); err != nil {
		t.Fatal(err)
	}
	families, err := b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range families {
		if f.GetName() == "omi_apid_chat_thumbnail_unsigned_total" {
			if v := f.GetMetric()[0].GetCounter().GetValue(); v != 0 {
				t.Fatal(v)
			}
			return
		}
	}
	t.Fatal("omi_apid_chat_thumbnail_unsigned_total is not exported")
}
