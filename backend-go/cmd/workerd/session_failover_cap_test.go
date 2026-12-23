package main

import (
	"math"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Ten seconds of audio on Soniox.
const failoverSend = 10.0 / 3600 * 0.12

func (f *handoverFixture) wantSpend(want float64) {
	f.t.Helper()
	spent, err := f.gpu.store.FailoverSpend(f.t.Context())
	if err != nil || math.Abs(spent-want) > 1e-9 {
		f.t.Fatalf("failover spend = %v, want %v: %v", spent, want, err)
	}
}

func TestFailoverCapHoldsSecondSends(t *testing.T) {
	for name, start := range map[string]func(*handoverFixture){
		"resend": func(f *handoverFixture) {
			f.admitVendor(session.Modulate)
			f.fail(session.Modulate, refusingVendor{})
		},
		"handed over": func(f *handoverFixture) {
			f.admit()
			f.failGPU(new(6.0))
			f.fail(session.Modulate, refusingVendor{})
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			// The first send is never held, whatever the cap.
			f.gpu.failoverUSD = 0
			start(f)
			f.wantSpend(0)
			vendor := &countingVendor{words: heardWords()}
			// More holds than a chunk has attempts.
			for range sessionstore.DefaultMaxAttempts + 1 {
				if !f.vendor(session.Soniox, vendor) {
					t.Fatal("held chunk is not claimable")
				}
				if f.vendor(session.Soniox, vendor) {
					t.Fatal("held chunk did not wait")
				}
				f.want(session.Pending, session.Soniox)
				f.exec("UPDATE session_chunks SET ready_at=now()")
			}
			if vendor.sends != 0 {
				t.Fatalf("sent %d times over the cap", vendor.sends)
			}
			f.gpu.failoverUSD = failoverSend * 1.5
			f.vendor(session.Soniox, vendor)
			f.want(session.Complete, session.Soniox)
			f.wantSpend(failoverSend)
		})
	}
}

// Python already paid for these sends, so the cap never holds them.
func TestSecondTranscriberIsCountedNotCapped(t *testing.T) {
	f := newHandoverFixture(t)
	registry := prometheus.NewRegistry()
	f.gpu.store.RegisterRouteEvents(registry)
	f.gpu.failoverUSD = 0
	f.admit()
	f.failGPU(new(6.0))
	f.vendor(session.Modulate, &countingVendor{})
	f.vendor(session.Soniox, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Soniox)
	f.wantSpend(0)
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	spent := 0.0
	for _, family := range families {
		if family.GetName() == "omi_go_batch_second_transcriber_usd_total" {
			for _, metric := range family.GetMetric() {
				spent += metric.GetCounter().GetValue()
			}
		}
	}
	// Ten seconds on Modulate cost half as much as on Soniox.
	if math.Abs(spent-1.5*failoverSend) > 1e-9 {
		t.Fatalf("counted $%v, want $%v", spent, 1.5*failoverSend)
	}
}

func TestFailoverCapIsSharedAndResetsDaily(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.fail(session.Modulate, refusingVendor{})
	leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	// Eight workers race for room for three sends.
	var passed atomic.Int32
	var group sync.WaitGroup
	for range 8 {
		group.Go(func() {
			err := f.gpu.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				ok, err := f.gpu.store.ReserveFailover(t.Context(), sc.Admitting(), leases[0], failoverSend*3.5)
				if ok {
					passed.Add(1)
				}
				return err
			})
			if err != nil {
				t.Error(err)
			}
		})
	}
	group.Wait()
	if passed.Load() != 3 {
		t.Fatalf("%d sends passed a cap for 3", passed.Load())
	}
	f.wantSpend(3 * failoverSend)
	f.exec("UPDATE queue_settings SET vendor_failover_day=vendor_failover_day-1")
	f.wantSpend(0)
}

func TestFailoverCapConfig(t *testing.T) {
	settings := preflightFullEnv()
	for raw, want := range map[string]float64{"": 20, "0": 0, "7.5": 7.5} {
		settings["GO_BATCH_FAILOVER_DAILY_USD"] = raw
		var cfg sessionConfig
		if err := cfg.read(envLookup(settings)); err != nil || cfg.failoverUSD != want {
			t.Fatalf("%q: %v %v", raw, cfg.failoverUSD, err)
		}
	}
	for _, raw := range []string{"-1", "NaN", "1001", "all"} {
		settings["GO_BATCH_FAILOVER_DAILY_USD"] = raw
		var cfg sessionConfig
		if err := cfg.read(envLookup(settings)); err == nil {
			t.Fatalf("accepted %q", raw)
		}
	}
}
