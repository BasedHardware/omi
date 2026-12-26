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
	if err := f.gpu.executeVendor(f.t.Context(), f.t.Context(), f.t.Context(), leases[0], vendor); err == nil {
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
	runtime := sessionRuntime{gpu: f.gpu, vendorConcurrency: 1, vendors: onlyVendor(session.Modulate, vendor)}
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

func onlyVendor(route session.Route, vendor sessionVendor) map[session.Route]sessionVendor {
	vendors := make(map[session.Route]sessionVendor, 1)
	vendors[route] = vendor
	return vendors
}

func TestFailedVendorSendGetsOneMoreFromTheOther(t *testing.T) {
	for _, order := range [][2]session.Route{{session.Modulate, session.Soniox}, {session.Soniox, session.Modulate}} {
		first, second := order[0], order[1]
		for reason, tc := range map[string]struct {
			vendor sessionVendor
		}{
			// A real client with an unusable input refuses before any send.
			"refused":    {&speech.Modulate{}},
			"unresolved": {refusingVendor{}},
			"no_words":   {&countingVendor{}},
		} {
			t.Run(string(first)+"/"+reason+"/recovers", func(t *testing.T) {
				f, registry := newHandoverFixture(t), prometheus.NewRegistry()
				f.gpu.store.RegisterRouteEvents(registry)
				f.admitVendor(first)
				f.fail(first, tc.vendor)
				f.want(session.Pending, second)
				f.wantPaidCalls(0)
				f.vendor(second, &countingVendor{words: heardWords()})
				f.want(session.Complete, second)
				f.wantPaidCalls(1)
				lost := map[string]float64{reason + "/retried/" + string(first): 1, reason + "/recovered/" + string(first): 1}
				if got := interruptedChunks(t, registry); !maps.Equal(got, lost) {
					t.Fatalf("metric = %v, want %v", got, lost)
				}
			})
			t.Run(string(first)+"/"+reason+"/exhausted", func(t *testing.T) {
				f, registry := newHandoverFixture(t), prometheus.NewRegistry()
				f.gpu.store.RegisterRouteEvents(registry)
				f.admitVendor(first)
				f.fail(first, tc.vendor)
				f.fail(second, tc.vendor)
				f.wantExhausted(second, reason)
				f.wantPaidCalls(0)
				lost := map[string]float64{reason + "/retried/" + string(first): 1, reason + "/failed/" + string(second): 1}
				if got := interruptedChunks(t, registry); !maps.Equal(got, lost) {
					t.Fatalf("metric = %v, want %v", got, lost)
				}
			})
		}
	}
}

func interruptedChunks(t *testing.T, registry *prometheus.Registry) map[string]float64 {
	t.Helper()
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
	return counted
}

// Recover reopens a failed chunk with the same mark. Its words say nothing about a second send.
func TestAReopenedChunkIsNotCountedAsRecovered(t *testing.T) {
	f, registry := newHandoverFixture(t), prometheus.NewRegistry()
	f.gpu.store.RegisterRouteEvents(registry)
	f.admitVendor(session.Modulate)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"recovered"}'`)
	f.vendor(session.Modulate, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Modulate)
	if got := interruptedChunks(t, registry); len(got) != 0 {
		t.Fatalf("metric = %v", got)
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
	counted := interruptedChunks(t, registry)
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

// stuckVendor never answers, so only the shutdown bound ends its call.
type stuckVendor struct {
	started chan struct{}
	store   *sessionstore.Store
	job     string
	resumed []string
}

func (v *stuckVendor) SendReserved(ctx context.Context, a queue.Admitting, in speech.Request) (speech.Transcript, error) {
	v.resumed = append(v.resumed, in.Job)
	if in.Job != "" {
		return speech.Transcript{Utterances: heardWords()}, nil
	}
	if v.job != "" {
		if err := v.store.RecordVendorJob(ctx, a, in.ChunkKey, in.Reservation, v.job); err != nil {
			return speech.Transcript{}, err
		}
	}
	v.started <- struct{}{}
	<-ctx.Done()
	if v.job != "" {
		return speech.Transcript{}, errors.Join(speech.ErrJobPending, ctx.Err())
	}
	return speech.Transcript{}, ctx.Err()
}

func TestShutdownRecordsACallItCutsOff(t *testing.T) {
	const job = "/transcriptions/6d644ac2-4406-4c0c-9216-f42c460f3138"
	for name, tc := range map[string]struct {
		route, next session.Route
		job         string
	}{
		"no job to resume": {session.Modulate, session.Soniox, ""},
		"saved Soniox job": {session.Soniox, session.Soniox, job},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admitVendor(tc.route)
			f.gpu.logger, f.gpu.shutdownCall = slog.Default(), 50*time.Millisecond
			vendor := &stuckVendor{started: make(chan struct{}, 1), store: f.gpu.store, job: tc.job}
			runtime := sessionRuntime{gpu: f.gpu, vendorConcurrency: 1, vendors: onlyVendor(tc.route, vendor)}
			signalled, sigterm := context.WithCancel(t.Context())
			defer sigterm()
			var group sync.WaitGroup
			runtime.startVendors(signalled, &group)
			<-vendor.started
			sigterm()
			group.Wait()
			f.want(session.Pending, tc.next)
			if tc.job == "" {
				return
			}
			// The next worker reads the paid job instead of buying another.
			leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim: %v %v", leases, err)
			}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), leases[0], vendor); err != nil {
				t.Fatal(err)
			}
			f.want(session.Complete, session.Soniox)
			if len(vendor.resumed) != 2 || vendor.resumed[1] != job {
				t.Fatalf("sends = %q", vendor.resumed)
			}
			f.wantPaidCalls(1)
		})
	}
}

func TestLostWorkersSavedJobIsResumedThenResent(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Soniox)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"vendor_job":"/transcriptions/x"}'`)
	for range 2 {
		f.loseVendor(session.Soniox)
		f.expire()
		f.want(session.Pending, session.Soniox)
		f.exec("UPDATE session_chunks SET ready_at=now()")
	}
	f.loseVendor(session.Soniox)
	f.expire()
	if row := f.want(session.Pending, session.Modulate); strings.Contains(string(row.Metadata), "vendor_job") {
		t.Fatalf("job kept for the other vendor: %s", row.Metadata)
	}
}

// Shutdown can start after the claim commits. Nothing is sent, and the lease goes back.
func TestShutdownBeforeDispatchReturnsTheLease(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	stopped, stop := context.WithCancel(t.Context())
	stop()
	vendor := &countingVendor{words: heardWords()}
	if err := f.gpu.executeVendor(stopped, t.Context(), t.Context(), leases[0], vendor); !errors.Is(err, context.Canceled) || vendor.sends != 0 {
		t.Fatalf("sends = %d, %v", vendor.sends, err)
	}
	f.want(session.Pending, session.Modulate)
}

// An allowance hold placed between the two sends stops the second until it lifts.
func TestAllowanceHoldStopsTheSecondSend(t *testing.T) {
	f := newHandoverFixture(t)
	f.admitVendor(session.Modulate)
	f.fail(session.Modulate, refusingVendor{})
	const hold = "UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'"
	f.exec(hold)
	if f.vendor(session.Soniox, &countingVendor{words: heardWords()}) {
		t.Fatal("held chunk claimed")
	}
	f.exec("UPDATE session_chunks SET received_at=now()-interval '1 hour'")
	depths, err := f.gpu.store.RouteDepths(t.Context(), sessionstore.DefaultMaxAttempts)
	if err != nil || len(depths) != 1 || depths[0].Pending != 1 || depths[0].OldestSeconds != 0 {
		t.Fatalf("held chunk counted as runnable: %+v %v", depths, err)
	}
	f.exec("UPDATE queue_tenants SET entitlement_check_at=NULL")
	leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.exec(hold)
	f.tenant(func(a queue.Admitting) error {
		granted, err := f.gpu.store.Authorize(t.Context(), a, handoverKey(), leases[0].Reservation())
		if granted {
			t.Fatal("held chunk granted")
		}
		return err
	})
}
