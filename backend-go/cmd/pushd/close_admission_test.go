package main

import (
	"context"
	"encoding/json"
	"os"
	"slices"
	"testing"
	"testing/synctest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
)

func TestPythonCloseAdmission(t *testing.T) {
	data, err := os.ReadFile("testdata/admission.json")
	if err != nil {
		t.Fatal(err)
	}
	var trace struct {
		Deadline float64      `json:"deadline"`
		Counts   [][5]float64 `json:"counts"`
	}
	if err = json.Unmarshal(data, &trace); err != nil {
		t.Fatal(err)
	}
	synctest.Test(t, func(t *testing.T) {
		m := newMetrics()
		c := custodySession{drains: newDrainRegistry(m, nil)}
		var held []context.CancelFunc
		var rows [][5]float64
		observe := func() {
			rows = append(rows, [5]float64{value(m.closeRefused.WithLabelValues("admission")), value(m.closeRefused.WithLabelValues("outstanding")), value(m.closeFull), value(m.closeExpired), value(m.closeLate)})
		}
		for range 3 {
			for range 5 {
				if _, finish, ok := c.admitClose(t.Context()); ok {
					held = append(held, finish)
				}
			}
			time.Sleep(time.Duration(trace.Deadline) * time.Second)
			synctest.Wait()
			observe()
		}
		if _, finish, ok := c.admitClose(t.Context()); ok {
			finish()
			t.Fatal("admitted beyond outstanding limit")
		}
		observe()
		for _, finish := range held {
			finish()
		}
		observe()
		if !slices.Equal(rows, trace.Counts) {
			t.Fatalf("observed %v, Python %v", rows, trace.Counts)
		}
		_, finish, ok := c.admitClose(t.Context())
		if !ok {
			t.Fatal("still at capacity after settlement")
		}
		finish()
	})
}

func TestCloseCapacityLeavesProducerHeld(t *testing.T) {
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	e.set(t, conversationRef(t, "r"), map[string]any{"record_lane_owner": "batch_live_v1"})
	c := e.socket(t, "r")
	c.tail(t.Context())
	c.drains = newDrainRegistry(e.m, e.log)
	c.drains.activeCloses = 4
	start := time.Now()
	if c.finish(t.Context(), "r") || c.closeFailures["r"] != 0 || c.retryAt["r"].Before(start.Add(500*time.Millisecond)) || c.retryAt["r"].After(time.Now().Add(2*time.Second)) {
		t.Fatal("capacity refusal should reschedule without consuming a failure")
	}
	if mapField(rowOf(t, e.raw, "r"), "record_upload_sessions")[c.minted["r"]] == nil {
		t.Fatal("producer disappeared before admission")
	}
	c.drains.activeCloses = 0
	delete(c.retryAt, "r")
	if !c.finish(t.Context(), "r") || rowOf(t, e.raw, "r")["record_audio_closed"] != true {
		t.Fatal("retry did not seal")
	}
}
