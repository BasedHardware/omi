package main

import (
	"context"
	"errors"
	"log/slog"
	"maps"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// cancellableVendor answers after a delay, or fails as net/http does once its context ends.
type cancellableVendor struct {
	started chan struct{}
	delay   time.Duration
}

func (v cancellableVendor) SendReserved(ctx context.Context, _ queue.Admitting, _ speech.Request) (speech.Transcript, error) {
	v.started <- struct{}{}
	select {
	case <-ctx.Done():
		return speech.Transcript{}, ctx.Err()
	case <-time.After(v.delay):
		return speech.Transcript{Utterances: heardWords()}, nil
	}
}

// admitVendor uploads ten seconds of audio routed straight to a vendor.
func (f *handoverFixture) admitVendor(route session.Route) {
	f.t.Helper()
	f.admit()
	f.exec(`UPDATE session_chunks SET route='` + string(route) + `',metadata='{"engine_epoch":1,"vendor_spans":[{"start":0,"end":6}]}'`)
}

// fail makes one vendor send that yields no transcript.
func (f *handoverFixture) fail(route session.Route, vendor sessionVendor) {
	f.t.Helper()
	leases, err := f.gpu.claimVendor(f.t.Context(), route)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("claim on %s: %v %v", route, leases, err)
	}
	if err := f.gpu.executeVendor(f.t.Context(), f.t.Context(), leases[0], vendor); err == nil {
		f.t.Fatal("failed send hidden")
	}
}

// loseVendor takes a grant and never reports, as a worker killed during its call.
func (f *handoverFixture) loseVendor(route session.Route) {
	f.t.Helper()
	leases, err := f.gpu.claimVendor(f.t.Context(), route)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("claim on %s: %v %v", route, leases, err)
	}
	f.tenant(func(a queue.Admitting) error {
		granted, err := f.gpu.store.Authorize(f.t.Context(), a, handoverKey(), leases[0].Reservation())
		if !granted {
			f.t.Fatal("vendor grant refused")
		}
		return err
	})
}

func (f *handoverFixture) expire() {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET lease_until=now() WHERE state='reserved'")
	if err := f.gpu.store.ExpireAuthorized(f.t.Context(), sessionstore.DefaultMaxAttempts); err != nil {
		f.t.Fatal(err)
	}
}

func (f *handoverFixture) wantPaidCalls(want int) {
	f.t.Helper()
	var calls int
	if err := f.pool.QueryRow(f.t.Context(), "SELECT COALESCE(sum(paid_calls),0) FROM owner_usage").Scan(&calls); err != nil || calls != want {
		f.t.Fatalf("paid calls = %d, want %d: %v", calls, want, err)
	}
}

func (f *handoverFixture) wantExhausted(route session.Route, reason string) {
	f.t.Helper()
	row := f.want(session.Failed, route)
	if !strings.Contains(string(row.Metadata), `"failure_reason": "`+reason+`"`) {
		f.t.Fatalf("no %s reason: %s", reason, row.Metadata)
	}
	for _, next := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		if f.vendor(next, &countingVendor{}) {
			f.t.Fatalf("exhausted chunk claimed on %s", next)
		}
	}
}

func TestVendorCallFinishesAndSettlesAfterShutdownStarts(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.gpu.logger = slog.Default()
	vendor := cancellableVendor{make(chan struct{}, 4), 300 * time.Millisecond}
	runtime := sessionRuntime{gpu: f.gpu, vendorConcurrency: 1, vendors: map[session.Route]sessionVendor{session.Modulate: vendor}}
	signalled, sigterm := context.WithCancel(t.Context())
	defer sigterm()
	var group sync.WaitGroup
	runtime.startVendors(signalled, &group)
	<-vendor.started
	sigterm()
	group.Wait()
	f.want(session.Complete, session.Modulate)
	f.wantPaidCalls(1)
}

func TestShutdownClaimsNothingFromAFreedSlot(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	stopped, stop := context.WithCancel(t.Context())
	stop()
	// Both cases of the slot select are ready, so repeat until each has been taken.
	for range 50 {
		var group sync.WaitGroup
		claimed, err := f.gpu.startVendor(stopped, session.Modulate, &countingVendor{}, make(chan struct{}, 1), &group)
		group.Wait()
		if claimed || !errors.Is(err, context.Canceled) {
			t.Fatalf("claimed %t during shutdown: %v", claimed, err)
		}
	}
	f.want(session.Pending, session.Modulate)
}

func TestFailedVendorSendGetsOneMoreFromTheOther(t *testing.T) {
	other := map[session.Route]session.Route{session.Modulate: session.Soniox, session.Soniox: session.Modulate}
	for first, second := range other {
		for reason, tc := range map[string]struct {
			vendor sessionVendor
		}{
			// A real client with an unusable input refuses before any send.
			"refused":    {&speech.Modulate{}},
			"unresolved": {refusingVendor{}},
			"no_words":   {&countingVendor{}},
		} {
			t.Run(string(first)+"/"+reason+"/recovers", func(t *testing.T) {
				f := newHandoverFixture(t)
				f.admitVendor(first)
				f.fail(first, tc.vendor)
				f.want(session.Pending, second)
				f.wantPaidCalls(0)
				f.vendor(second, &countingVendor{words: heardWords()})
				f.want(session.Complete, second)
				f.wantPaidCalls(1)
			})
			t.Run(string(first)+"/"+reason+"/exhausted", func(t *testing.T) {
				f := newHandoverFixture(t)
				f.admitVendor(first)
				f.fail(first, tc.vendor)
				f.fail(second, tc.vendor)
				f.wantExhausted(second, reason)
				f.wantPaidCalls(0)
			})
		}
	}
}

// A lost worker uses up the same single resend, whatever ended the first send.
func TestLostVendorCallsStillSendAtMostTwice(t *testing.T) {
	f := newHandoverFixture(t)
	registry := prometheus.NewRegistry()
	f.gpu.store.RegisterRouteEvents(registry)
	f.admitVendor(session.Soniox)
	f.loseVendor(session.Soniox)
	f.expire()
	f.want(session.Pending, session.Modulate)
	f.loseVendor(session.Modulate)
	f.expire()
	f.expire()
	f.wantExhausted(session.Modulate, "lease_expired")
	f.wantPaidCalls(0)
	families, err := registry.Gather()
	if err != nil {
		t.Fatal(err)
	}
	counted := make(map[string]float64)
	for _, family := range families {
		if family.GetName() != "omi_go_batch_interrupted_chunks_total" {
			continue
		}
		for _, metric := range family.GetMetric() {
			var labels []string
			for _, label := range metric.GetLabel() {
				labels = append(labels, label.GetValue())
			}
			if value := metric.GetCounter().GetValue(); value > 0 {
				counted[strings.Join(labels, "/")] = value
			}
		}
	}
	if want := map[string]float64{"lease_expired/retried/soniox": 1, "lease_expired/failed/modulate": 1}; !maps.Equal(counted, want) {
		t.Fatalf("metric = %v, want %v", counted, want)
	}
}

func TestHandedOverChunkLostOnModulateStillGetsSoniox(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.failGPU(new(6.0))
	f.loseVendor(session.Modulate)
	f.expire()
	f.want(session.Pending, session.Soniox)
	f.fail(session.Soniox, refusingVendor{})
	f.wantExhausted(session.Soniox, "unresolved")
	f.wantPaidCalls(0)
}

func TestLostGPUWorkerRetriesWithBackoffThenGoesToAVendor(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	for attempt, backoff := range []float64{5, 10} {
		f.claimGPU(nil)
		f.expire()
		f.want(session.Pending, session.GPU)
		var wait float64
		if err := f.pool.QueryRow(t.Context(), "SELECT extract(epoch FROM ready_at-now())::float8 FROM session_chunks").Scan(&wait); err != nil ||
			wait > backoff || wait < backoff-4 {
			t.Fatalf("attempt %d waits %v s, want about %v: %v", attempt+1, wait, backoff, err)
		}
		f.exec("UPDATE session_chunks SET ready_at=now()")
	}
	f.claimGPU(nil)
	f.expire()
	f.want(session.Pending, session.Modulate)
	f.wantPaidCalls(0)
	f.vendor(session.Modulate, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Modulate)
	f.wantPaidCalls(1)
}

func TestLostGPUWorkerFailsWhenHandoverIsOff(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.exec("UPDATE session_chunks SET attempts=2")
	f.claimGPU(nil)
	f.expire()
	f.wantExhausted(session.GPU, "lease_expired")
	f.wantPaidCalls(0)
}

func TestDeletedOrRefusedAudioIsNeverResent(t *testing.T) {
	const purge = "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions"
	for name, refuse := range map[string]func(*handoverFixture){
		"deleted":         func(f *handoverFixture) { f.exec("UPDATE sessions SET deleted_at=now()") },
		"queued deletion": func(f *handoverFixture) { f.exec(purge) },
		"refused": func(f *handoverFixture) {
			err := f.privacy.Apply(f.t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true})
			if err != nil {
				f.t.Fatal(err)
			}
		},
	} {
		for _, route := range []session.Route{session.Modulate, session.GPU} {
			t.Run(name+"/lost on "+string(route), func(t *testing.T) {
				f := newHandoverFixture(t)
				if route == session.GPU {
					f.admit()
					f.claimGPU(nil)
				} else {
					f.admitVendor(route)
					f.loseVendor(route)
				}
				refuse(f)
				f.expire()
				f.want(session.Failed, route)
			})
		}
		t.Run(name+"/after a failed send", func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(session.Modulate)
			f.fail(session.Modulate, refusingVendor{})
			f.want(session.Pending, session.Soniox)
			refuse(f)
			vendor := &countingVendor{words: heardWords()}
			f.vendor(session.Soniox, vendor)
			if vendor.sends != 0 {
				t.Fatal("deleted audio was sent again")
			}
		})
	}
}
