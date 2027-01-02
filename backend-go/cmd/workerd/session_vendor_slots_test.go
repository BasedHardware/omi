package main

import (
	"context"
	"log/slog"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorConcurrencyConfig(t *testing.T) {
	t.Parallel()
	var cfg sessionConfig
	if err := cfg.read(envLookup(fixtureEnv())); err != nil || cfg.vendorConcurrency != 0 {
		t.Fatalf("disabled session: %d %v", cfg.vendorConcurrency, err)
	}
	env := preflightFullEnv()
	if err := cfg.read(envLookup(env)); err != nil || cfg.vendorConcurrency != 2 {
		t.Fatalf("default concurrency: %d %v", cfg.vendorConcurrency, err)
	}
	for _, raw := range []string{"0", "33", "bad", "", "24+", "+8", "0+8", "24+0", "25+8", "-1+8", "33+-8", "24+4+4"} {
		env["GO_BATCH_VENDOR_CONCURRENCY"] = raw
		if err := cfg.read(envLookup(env)); err == nil {
			t.Fatalf("accepted concurrency %q", raw)
		}
	}
	env["GO_BATCH_VENDOR_CONCURRENCY"] = "32"
	if err := cfg.read(envLookup(env)); err != nil || cfg.vendorConcurrency != 32 {
		t.Fatalf("upper bound: %d %v", cfg.vendorConcurrency, err)
	}
	if cfg.sonioxConcurrency != 0 {
		t.Fatalf("a single number split the slots: soniox=%d", cfg.sonioxConcurrency)
	}
	env["GO_BATCH_VENDOR_CONCURRENCY"] = "24+8"
	if err := cfg.read(envLookup(env)); err != nil || cfg.vendorConcurrency != 32 || cfg.sonioxConcurrency != 8 {
		t.Fatalf("split: total=%d soniox=%d %v", cfg.vendorConcurrency, cfg.sonioxConcurrency, err)
	}
}

// Each vendor fills its own slots and no more while the other is full and stuck.
func TestVendorDispatchSplitSlots(t *testing.T) {
	env := preflightFullEnv()
	env["GO_BATCH_VENDOR_CONCURRENCY"] = "3+1"
	var cfg sessionConfig
	if err := cfg.read(envLookup(env)); err != nil {
		t.Fatal(err)
	}
	for _, full := range []session.Route{session.Modulate, session.Soniox} {
		t.Run(string(full)+" full first", func(t *testing.T) {
			store, _, _, q := openSessionHTTPTestStores(t)
			gpu := sessionGPU{store: store, queue: q, logger: slog.Default()}
			limits := make(map[session.Route]int)
			limits[session.Modulate], limits[session.Soniox] = 3, 1
			other := session.Soniox
			if full == session.Soniox {
				other = session.Modulate
			}
			release := make(chan struct{})
			vendors := make(map[session.Route]sessionVendor)
			started := make(map[session.Route]chan struct{})
			for route := range limits {
				started[route] = make(chan struct{}, 8)
				vendors[route] = blockingVendor{started[route], release}
			}
			// Two more chunks than slots, so a leaked slot would start one.
			work := slices.Repeat([]session.Route{full}, limits[full]+2)
			seedVendorWork(t, &gpu, work)
			runtime := sessionRuntime{gpu: gpu, vendorConcurrency: cfg.vendorConcurrency, sonioxConcurrency: cfg.sonioxConcurrency, vendors: vendors}
			expect := func(route session.Route) {
				t.Helper()
				for range limits[route] {
					select {
					case <-started[route]:
					case <-time.After(5 * time.Second):
						t.Fatalf("%s did not fill its own slots", route)
					}
				}
			}
			ctx, cancel := context.WithCancel(t.Context())
			var group sync.WaitGroup
			runtime.startVendors(ctx, &group)
			defer func() { cancel(); close(release); group.Wait() }()
			expect(full)
			// Admitting the first chunks again changes nothing.
			seedVendorWork(t, &gpu, append(work, slices.Repeat([]session.Route{other}, limits[other]+2)...))
			expect(other)
			select {
			case <-started[session.Modulate]:
				t.Fatal("Modulate exceeded its slots")
			case <-started[session.Soniox]:
				t.Fatal("Soniox exceeded its slots")
			case <-time.After(1200 * time.Millisecond):
			}
		})
	}
}
