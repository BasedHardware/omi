package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// holdConnections takes every connection the session store may use, for a while.
func (f *handoverFixture) holdConnections(d time.Duration) (wait func()) {
	f.t.Helper()
	for range f.pool.Config().MaxConns {
		conn, err := f.pool.Acquire(f.t.Context())
		if err != nil {
			f.t.Fatal(err)
		}
		time.AfterFunc(d, conn.Release)
	}
	return func() {
		for f.pool.Stat().AcquiredConns() > 0 {
			time.Sleep(10 * time.Millisecond)
		}
	}
}

// A piece's check waits out a short stall of the worker's connections. A phone's
// receipt does not.
func TestPieceCheckWaitsOutAShortStall(t *testing.T) {
	for _, tc := range []struct {
		name      string
		held      time.Duration
		receipt   bool
		answered  bool
		low, high time.Duration
	}{
		{"piece, free", 0, false, true, 0, 300 * time.Millisecond},
		{"piece, short stall", 600 * time.Millisecond, false, true, 550 * time.Millisecond, 990 * time.Millisecond},
		{"piece, long stall", 1500 * time.Millisecond, false, false, 950 * time.Millisecond, 1400 * time.Millisecond},
		{"receipt, short stall", 600 * time.Millisecond, true, false, 300 * time.Millisecond, 550 * time.Millisecond},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			f.gpu.store.ObserveDeletionStep = newDeletionTimes(reg)
			f.admitVendor(session.Modulate)
			f.exec("UPDATE sessions SET conversation_id='bound'")
			if _, err := f.db.Raw.Doc("users/owner/conversations/bound").Set(t.Context(), map[string]any{"deleted": false}); err != nil {
				t.Fatal(err)
			}
			f.tenant(func(a queue.Admitting) error {
				wait := func() {}
				if tc.held > 0 {
					wait = f.holdConnections(tc.held)
				}
				defer wait()
				began := time.Now()
				var err error
				if tc.receipt {
					err = f.gpu.store.CheckVendorDeletion(t.Context(), a, "", handoverKey().UploadID())
				} else {
					err = f.gpu.store.CheckVendorSend(t.Context(), a, handoverKey(), sessionstore.BeforeGrant)
				}
				took := time.Since(began)
				if tc.answered != (err == nil) || !tc.answered && !errors.Is(err, context.DeadlineExceeded) {
					t.Errorf("answer %v", err)
				}
				if took < tc.low || took > tc.high {
					t.Errorf("took %v", took)
				}
				return nil
			})
			want := map[string]uint64{"connection/done": 1, "query/done": 1, "documents/done": 1}
			if tc.receipt {
				want = map[string]uint64{}
			} else if !tc.answered {
				want = map[string]uint64{"connection/timeout": 1}
			}
			got := deletionSteps(t, reg)
			if len(got) != len(want) {
				t.Fatalf("steps %v, want %v", got, want)
			}
			for step, n := range want {
				if got[step] != n {
					t.Fatalf("steps %v, want %v", got, want)
				}
			}
		})
	}
}

func deletionSteps(t *testing.T, reg *prometheus.Registry) map[string]uint64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	out := map[string]uint64{}
	for _, family := range families {
		for _, metric := range family.GetMetric() {
			labels := map[string]string{}
			for _, label := range metric.GetLabel() {
				labels[label.GetName()] = label.GetValue()
			}
			out[labels["step"]+"/"+labels["outcome"]] = metric.GetHistogram().GetSampleCount()
		}
	}
	return out
}
