package main

import (
	"context"
	"errors"
	"sync"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorGatePausesProbesAndResumes(t *testing.T) {
	now := time.Unix(1_800_000_000, 0)
	g := &vendorGate{limit: 2}
	if !g.enter(now) || !g.enter(now) || g.enter(now) {
		t.Fatal("one vendor exceeded its share of the slots")
	}
	g.leave()
	g.leave()
	for range vendorPauseAfter - 1 {
		g.record(now, vendorOutage)
	}
	g.record(now, vendorServing) // a success breaks the run
	for range vendorPauseAfter - 1 {
		g.record(now, vendorOutage)
	}
	if reason, _ := g.paused(now); reason != vendorServing {
		t.Fatalf("paused early: %s", reason)
	}
	start := now
	g.record(now, vendorCredentials)
	g.record(now, vendorOutage) // a straggler does not extend the pause
	if reason, _ := g.paused(now); reason != vendorCredentials || g.enter(now.Add(vendorPauseMin-time.Second)) {
		t.Fatalf("reason %s, or claimed while paused", reason)
	}
	for _, delay := range []time.Duration{time.Minute, 2 * time.Minute, 4 * time.Minute, 5 * time.Minute, 5 * time.Minute} {
		now = now.Add(delay)
		if !g.enter(now) || g.enter(now) {
			t.Fatalf("want one probe after %s", delay)
		}
		g.record(now, vendorOutage)
		g.leave()
	}
	if reason, since := g.paused(now); reason != vendorOutage || since != now.Sub(start) {
		t.Fatalf("paused for %s, %s", reason, since)
	}
	now = now.Add(vendorPauseMax)
	if !g.enter(now) {
		t.Fatal("no probe")
	}
	g.record(now, vendorServing)
	if !g.enter(now) {
		t.Fatal("still paused after a success")
	}
}

func TestOnlyVendorFaultsPauseAVendor(t *testing.T) {
	fault := func(cause queue.Cause) error {
		return errors.Join(queue.Classify(errors.New("vendor"), queue.Fail(cause)))
	}
	for _, tc := range []struct {
		err  error
		want vendorDown
	}{
		{nil, vendorServing},
		{fault(speech.CauseInput), vendorServing},
		{fault(speech.CauseInvalidReply), vendorServing},
		{context.Canceled, vendorServing},
		{context.DeadlineExceeded, vendorOutage},
		{speech.ErrJobPending, vendorOutage},
		{fault(speech.CauseUnresolved), vendorOutage},
		{fault(speech.CauseProviderRateLimit), vendorOutage},
		{fault(speech.CauseManagedKey), vendorCredentials},
		{fault(speech.CauseProviderBudget), vendorBalance},
	} {
		if got := classifyVendorDown(tc.err); got != tc.want {
			t.Errorf("%v = %q, want %q", tc.err, got, tc.want)
		}
	}
}

func TestPausedVendorsChunkWaitsWithBothSends(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.gates = newVendorGates(prometheus.NewRegistry(), 6)
	f.admitVendor(session.Modulate)
	for range vendorPauseAfter {
		f.gpu.gates[session.Modulate].record(time.Now(), vendorOutage)
	}
	vendor := &countingVendor{words: heardWords()}
	pass := func() bool {
		var group sync.WaitGroup
		claimed, err := f.gpu.enterVendor(t.Context(), session.Modulate, vendor, make(chan struct{}, 1), &group)
		group.Wait()
		if err != nil {
			t.Fatal(err)
		}
		return claimed
	}
	if pass() || vendor.sends != 0 {
		t.Fatal("sent to a paused vendor")
	}
	f.want(session.Pending, session.Modulate)
	f.gpu.gates[session.Modulate].record(time.Now(), vendorServing)
	if !pass() {
		t.Fatal("not claimed after the vendor came back")
	}
	f.want(session.Complete, session.Modulate)
}

// failingVendor answers every send with the same vendor-side error.
type failingVendor struct {
	cause queue.Cause
	sends int
}

func (v *failingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	v.sends++
	return speech.Transcript{}, queue.Classify(errors.New("down"), queue.Fail(v.cause))
}

// A chunk on its second send waits for a vendor that is down. Audio that itself makes
// healthy vendors answer 5xx looks the same, so it must stop after its three tries and
// must not pause either vendor.
func TestChunkThatBreaksVendorsStopsAndPausesNobody(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.gates = newVendorGates(prometheus.NewRegistry(), 6)
	f.admitVendor(session.Modulate)
	vendor := &failingVendor{cause: speech.CauseUnresolved}
	f.fail(session.Modulate, vendor)
	for range sessionstore.DefaultMaxAttempts - 1 {
		f.fail(session.Soniox, vendor)
		f.want(session.Pending, session.Soniox)
		if f.vendor(session.Soniox, &countingVendor{}) {
			t.Fatal("retried at once")
		}
		f.exec("UPDATE session_chunks SET ready_at=now()")
	}
	f.fail(session.Soniox, vendor)
	f.wantExhausted(session.Soniox, "unresolved")
	if vendor.sends != 4 {
		t.Fatalf("sends = %d, want 4", vendor.sends)
	}
	for route, gate := range f.gpu.gates {
		if reason, _ := gate.paused(time.Now()); reason != vendorServing || !gate.enter(time.Now()) {
			t.Fatalf("one chunk paused %s: %s", route, reason)
		}
	}
}

// The normal Soniox send of audio the GPU failed is outside the daily cap, but trying it
// again after an outage is not.
func TestRetriedSecondTranscriberIsCharged(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.gates = newVendorGates(prometheus.NewRegistry(), 6)
	f.admit()
	f.failGPU(new(6.0))
	f.vendor(session.Modulate, &countingVendor{})
	f.fail(session.Soniox, &failingVendor{cause: speech.CauseUnresolved})
	f.wantSpend(0)
	f.exec("UPDATE session_chunks SET ready_at=now()")
	f.vendor(session.Soniox, &countingVendor{words: heardWords()})
	f.want(session.Complete, session.Soniox)
	f.wantSpend(failoverSend)
}

// A refusal that was certainly not billed uses no try, however often it repeats.
func TestSecondSendOutlastsUnbilledRefusals(t *testing.T) {
	f := newHandoverFixture(t)
	f.gpu.gates = newVendorGates(prometheus.NewRegistry(), 6)
	f.admitVendor(session.Modulate)
	f.fail(session.Modulate, &failingVendor{cause: speech.CauseUnresolved})
	leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
	for range sessionstore.DefaultMaxAttempts + 2 {
		if err != nil || len(leases) != 1 {
			t.Fatalf("claim: %v %v", leases, err)
		}
		f.tenant(func(a queue.Admitting) error {
			granted, err := f.gpu.store.Authorize(t.Context(), a, handoverKey(), leases[0].Reservation())
			if !granted || err != nil {
				t.Fatalf("grant: %t %v", granted, err)
			}
			waiting, err := f.gpu.store.WaitForVendor(t.Context(), a, leases[0], sessionstore.VendorRefused, 0)
			if !waiting {
				t.Fatal("refused chunk stopped waiting")
			}
			return err
		})
		leases, err = f.gpu.claimVendor(t.Context(), session.Soniox)
	}
}
