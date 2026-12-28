package main

import (
	"context"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func lossFixture(t *testing.T, stage string) (*wordLossWindow, *prometheus.Registry) {
	t.Helper()
	reg := prometheus.NewPedanticRegistry()
	client := redistest.Open(t, os.Getenv)
	w := newWordLossWindow(client, stage, []byte(strings.Repeat("a", 32)), reg, &leader{held: true})
	return w, reg
}

func lossValues(t *testing.T, reg *prometheus.Registry) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	values := make(map[string]float64)
	for _, family := range families {
		for _, m := range family.GetMetric() {
			if len(m.GetLabel()) != 0 {
				t.Fatal("no-words measurements must have no labels")
			}
			values[strings.TrimPrefix(family.GetName(), "omi_go_batch_no_words_")] = m.GetGauge().GetValue() + m.GetCounter().GetValue()
		}
	}
	return values
}

func TestWordLossAcrossWorkers(t *testing.T) {
	ctx := t.Context()
	stage := redistest.Unique(t, "test")
	first, reg := lossFixture(t, stage)
	second, _ := lossFixture(t, stage)
	c := session.Chunk{UID: "private-owner", SessionID: "private-recording", Route: session.Modulate, CaptureEnd: 1.25,
		Metadata: []byte(`{"vendor_resend":"no_words","vendor_job":"private-job"}`)}
	check := func(n, recordings, urgent float64) {
		t.Helper()
		if err := first.refresh(ctx, time.Now()); err != nil {
			t.Fatal(err)
		}
		got := lossValues(t, reg)
		if len(got) != 14 || got["both_pieces_last_hour"] != n || got["both_recordings_last_hour"] != recordings ||
			got["both_source_seconds_last_hour"] != n*1.25 || got["urgent_last_hour"] != urgent || got["unconfirmed_total"] != 0 {
			t.Fatalf("unexpected window %v", got)
		}
	}
	check(0, 0, 0)
	for i := range 9 {
		c.Key = session.IdempotencyKey(fmt.Sprintf("private-piece-%d", i))
		first.record(ctx, c)
		second.record(ctx, c)
	}
	check(9, 1, 0)
	r, err := first.client.Do(ctx, "ZRANGE", first.key, "0", "1")
	if err != nil || len(r.Items) != 2 {
		t.Fatal("missing window members")
	}
	for _, v := range r.Items {
		if strings.Contains(v.Str, "private") {
			t.Fatal("raw input in window")
		}
	}
	// Move two members outside the window without waiting an hour.
	if _, err = first.client.Do(ctx, "ZADD", first.key, "1", r.Items[0].Str, "1", r.Items[1].Str); err != nil {
		t.Fatal(err)
	}
	c.UID = "different-owner"
	second.record(ctx, c)
	check(8, 2, 0)
	c.Key = "another-piece"
	second.record(ctx, c)
	check(9, 2, 1)
	if ttl, _, expires, ttlErr := first.client.TTL(ctx, first.key); ttlErr != nil || !expires || ttl > time.Hour {
		t.Fatal("unbounded window")
	}
	if err = first.refresh(ctx, time.Now().Add(-2*ageFresh)); err != nil {
		t.Fatal(err)
	}
	if len(lossValues(t, reg)) != 1 {
		t.Fatal("stale gauges remained visible")
	}
	first.lead.held = false
	if err = first.refresh(ctx, time.Now()); err != nil {
		t.Fatal(err)
	}
	if len(lossValues(t, reg)) != 1 {
		t.Fatal("follower exported counts")
	}
}

func TestWordLossCommittedVendorPaths(t *testing.T) {
	for _, tc := range []struct {
		name          string
		first, second session.Route
		vendor        sessionVendor
		class         string
		urgent        float64
	}{
		{"both", session.Soniox, session.Modulate, &countingVendor{}, "both", 0},
		{"reverse", session.Modulate, session.Soniox, &countingVendor{}, "both", 0},
		{"only one recognition", session.Modulate, session.Soniox, &speech.Modulate{}, "single", 1},
		{"lost first answer", session.Soniox, session.Modulate, refusingVendor{}, "unknown", 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			w, reg := lossFixture(t, redistest.Unique(t, "test"))
			f := newHandoverFixture(t)
			f.gpu.store.ObserveWordLoss = w.record
			f.admitVendor(tc.first)
			f.fail(tc.first, tc.vendor)
			if n, err := w.client.Do(t.Context(), "ZCARD", w.key); err != nil || n.Int != 0 {
				t.Fatal("retry was counted")
			}
			f.fail(tc.second, &countingVendor{})
			f.want(session.Failed, tc.second)
			f.wantPaidCalls(0)
			if err := w.refresh(t.Context(), time.Now()); err != nil {
				t.Fatal(err)
			}
			got := lossValues(t, reg)
			if got[tc.class+"_pieces_last_hour"] != 1 || got[tc.class+"_source_seconds_last_hour"] != 10 ||
				got["urgent_last_hour"] != tc.urgent || got["gpu_words_pieces_last_hour"] != 0 {
				t.Fatalf("unexpected final %v", got)
			}
		})
	}
}

func TestWordLossGPUWordsAndVAD(t *testing.T) {
	for _, tc := range []struct {
		reason string
		words  float64
	}{{"empty_asr", 0}, {"no_owned_words", 1}} {
		t.Run(tc.reason, func(t *testing.T) {
			w, reg := lossFixture(t, redistest.Unique(t, "test"))
			f := newHandoverFixture(t)
			f.gpu.store.ObserveWordLoss = w.record
			f.admit()
			report := f.claimGPU(new(6.0))
			report.Evidence.WorkerFailure = fmt.Appendf(nil, `{"stage":"asr_recovery","reason":"%s"}`, tc.reason)
			if _, err := f.gpu.Settle(t.Context(), report); err != nil {
				t.Fatal(err)
			}
			f.vendor(session.Modulate, &countingVendor{})
			f.vendor(session.Soniox, &countingVendor{})
			f.want(session.Complete, session.Soniox)
			if err := w.refresh(t.Context(), time.Now()); err != nil {
				t.Fatal(err)
			}
			got := lossValues(t, reg)
			if got["both_pieces_last_hour"] != 1 || got["gpu_words_pieces_last_hour"] != tc.words || got["urgent_last_hour"] != tc.words {
				t.Fatalf("GPU evidence %v", got)
			}
		})
	}
}

func TestWordLossMissingHistoryAndRedisFailure(t *testing.T) {
	w, reg := lossFixture(t, redistest.Unique(t, "test"))
	c := session.Chunk{UID: "u", SessionID: "r", Route: session.Modulate, CaptureEnd: 3}
	for i, meta := range []string{"", "{", "null", `{"vendor_resend":"second_error"}`, `{"vendor_resend":"recovered"}`, `{"vendor_resend":"error"}`} {
		c.Metadata = []byte(meta)
		c.Key = session.IdempotencyKey(fmt.Sprint(i))
		w.record(t.Context(), c)
	}
	if err := w.refresh(t.Context(), time.Now()); err != nil {
		t.Fatal(err)
	}
	got := lossValues(t, reg)
	if got["unknown_pieces_last_hour"] != 6 || got["urgent_last_hour"] != 0 {
		t.Fatal(got)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	w.record(ctx, c)
	if w.refresh(ctx, time.Now()) == nil {
		t.Fatal("read succeeded after cancellation")
	}
	if lost := lossValues(t, reg); len(lost) != 1 || lost["unconfirmed_total"] != 1 {
		t.Fatal(lost)
	}
}

func TestWordLossUnavailableDuringCommit(t *testing.T) {
	w, reg := lossFixture(t, redistest.Unique(t, "test"))
	f := newHandoverFixture(t)
	f.gpu.store.ObserveWordLoss = w.record
	f.admitVendor(session.Modulate)
	vendor := &countingVendor{}
	f.fail(session.Modulate, vendor)
	// A wrong-type error forces a Redis failure on the terminal transition.
	if err := w.client.SetEX(t.Context(), w.key, "wrong type", time.Minute); err != nil {
		t.Fatal(err)
	}
	f.fail(session.Soniox, vendor)
	f.want(session.Failed, session.Soniox)
	f.wantPaidCalls(0)
	if vendor.sends != 2 || f.vendor(session.Modulate, vendor) || f.vendor(session.Soniox, vendor) {
		t.Fatal("telemetry failure changed send budget")
	}
	if got := lossValues(t, reg); got["unconfirmed_total"] != 1 {
		t.Fatal(got)
	}
}
