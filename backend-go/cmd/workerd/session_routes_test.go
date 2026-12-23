package main

import (
	"log/slog"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRouteMetrics(t *testing.T) {
	ctx := t.Context()
	store, _, pool, q := openSessionHTTPTestStores(t)
	gpu := sessionGPU{store: store, queue: q, logger: slog.Default()}
	reg := prometheus.NewRegistry()
	count429 := registerRoutes(reg, &gpu)
	// First admit one chunk, then submit a mixed replay/new upload population.
	seedVendorWork(t, &gpu, []session.Route{session.Soniox})
	seedVendorWork(t, &gpu, []session.Route{session.Soniox, session.Modulate, session.GPU})
	if _, err := pool.Exec(ctx, `UPDATE session_chunks SET received_at=now()-interval '1 hour',
		ready_at=CASE WHEN route='gpu' THEN 'infinity' ELSE now() END`); err != nil {
		t.Fatal(err)
	}
	read := func() map[string]float64 {
		t.Helper()
		families, err := reg.Gather()
		if err != nil {
			t.Fatal(err)
		}
		out := map[string]float64{}
		for _, family := range families {
			for _, metric := range family.GetMetric() {
				key := family.GetName()
				for _, label := range metric.GetLabel() {
					if label.GetName() != "route" && label.GetName() != "outcome" && label.GetName() != "cause" {
						t.Fatalf("unexpected label %s", label.GetName())
					}
					key += "/" + label.GetValue()
				}
				out[key] = metric.GetCounter().GetValue() + metric.GetGauge().GetValue()
			}
		}
		return out
	}
	const prefix = "omi_go_batch_route_"
	before := read()
	for _, route := range []string{"soniox", "modulate", "gpu"} {
		if before[prefix+"chunks_total/admitted/"+route] != 1 || before[prefix+"pending/"+route] != 1 {
			t.Fatalf("admission/depth %v", before)
		}
	}
	if before[prefix+"oldest_runnable_age_seconds/gpu"] != 0 || before[prefix+"oldest_runnable_age_seconds/soniox"] < 3600 {
		t.Fatalf("runnable age %v", before)
	}
	// The autoscaler counts only work a GPU may claim now and that arrived on time.
	backlog := func(set string) float64 {
		t.Helper()
		if _, err := pool.Exec(ctx, "UPDATE session_chunks SET "+set+" WHERE route='gpu'"); err != nil {
			t.Fatal(err)
		}
		return read()[prefix+"foreground_runnable/gpu"]
	}
	const onTime = "ready_at=now(),received_at=now(),capture_start_s=extract(epoch FROM now())-61,capture_end_s=extract(epoch FROM now())-60"
	for _, step := range []struct {
		set  string
		want float64
	}{
		{onTime, 1},
		{"capture_start_s=capture_start_s-901,capture_end_s=capture_end_s-901", 0}, // late: idle capacity only
		{onTime, 1},
		{"ready_at='infinity'", 0}, // parked
		{onTime, 1},
		{"attempts=100", 0}, // exhausted
		{"attempts=0", 1},
	} {
		if got := backlog(step.set); got != step.want {
			t.Fatalf("foreground runnable after %s = %v, want %v", step.set, got, step.want)
		}
	}
	if _, err := pool.Exec(ctx, "UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'"); err != nil {
		t.Fatal(err)
	}
	if held := read(); held[prefix+"foreground_runnable/gpu"] != 0 || held[prefix+"pending/gpu"] != 1 {
		t.Fatalf("held work counted as runnable %v", held)
	}
	if _, err := pool.Exec(ctx, "UPDATE queue_tenants SET entitlement_check_at=NULL"); err != nil {
		t.Fatal(err)
	}
	slots := make(chan struct{}, 1)
	var group sync.WaitGroup
	vendor := blockingVendor{make(chan struct{}, 1), make(chan struct{})}
	release := sync.OnceFunc(func() { close(vendor.release); group.Wait() })
	defer release()
	if claimed, err := gpu.startVendor(ctx, session.Soniox, vendor, slots, &group); err != nil || !claimed {
		t.Fatalf("claim: %v, %v", claimed, err)
	}
	select {
	case <-vendor.started:
	case <-time.After(3 * time.Second):
		t.Fatal("vendor did not start")
	}
	during := read()
	if during[prefix+"slots_in_use/soniox"] != 1 || during[prefix+"reserved/soniox"] != 1 || during[prefix+"pending/soniox"] != 0 {
		t.Fatalf("in flight %v", during)
	}
	release()
	count429[session.Modulate]()
	if claimed, err := gpu.startVendor(ctx, session.Modulate, &refusedVendor{}, slots, &group); err != nil || !claimed {
		t.Fatalf("claim: %v, %v", claimed, err)
	}
	group.Wait()
	after := read()
	if after[prefix+"slots_in_use/soniox"] != 0 || after[prefix+"slot_seconds_total/soniox"] <= 0 ||
		after[prefix+"chunks_total/settled/soniox"] != 1 || after[prefix+"chunks_total/failed/modulate"] != 0 ||
		after["omi_go_batch_interrupted_chunks_total/no_words/retried/modulate"] != 1 ||
		after[prefix+"http_429_total/modulate"] != 1 || after[prefix+"reserved/soniox"] != 0 {
		t.Fatalf("settlement %v", after)
	}
}
