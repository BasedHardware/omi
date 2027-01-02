package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f *handoverFixture) listServerTextOff(off bool) {
	f.t.Helper()
	member := map[string]any{"cohorts": map[string]any{"prod": map[string]any{"no-server-text": off, "v3-full-cards": true}}}
	if _, err := f.db.Raw.Doc("rollout_cohorts/owner").Set(f.t.Context(), member); err != nil {
		f.t.Fatal(err)
	}
}

// waiting returns the attempts charged and the seconds until the chunk is asked again.
func (f *handoverFixture) waiting() (attempts int, seconds float64) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), `SELECT attempts,EXTRACT(EPOCH FROM ready_at-now())::float8 FROM session_chunks
		WHERE state='pending' AND reservation IS NULL AND lease_until IS NULL AND authorized_at IS NULL AND object_uri<>''`).Scan(&attempts, &seconds); err != nil {
		f.t.Fatal(err)
	}
	return attempts, seconds
}

func (f *handoverFixture) pull() []batchLeaseWire {
	f.t.Helper()
	leases, err := f.gpu.Pull(f.t.Context(), batch.PullRequest{Limit: 4, BackfillSlots: 4, MaxItemSeconds: 7200})
	if err != nil {
		f.t.Fatal(err)
	}
	return leases
}

// The list stops our own model and both vendors. The chunk keeps its audio and its attempts
// through more passes than its attempt cap, and is transcribed once its owner leaves the list.
func TestServerTextOffHoldsEveryRecogniser(t *testing.T) {
	t.Parallel()
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox} {
		t.Run(string(route), func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			reg := prometheus.NewRegistry()
			f.gpu.store.ObserveServerText = newServerTextMetrics(reg)
			vendor := &countingVendor{words: heardWords()}
			pass := func() bool { f.vendor(route, vendor); return vendor.sends > 0 }
			if route == session.GPU {
				pass = func() bool { return len(f.pull()) > 0 }
				f.admit()
			} else {
				f.admitVendor(route)
			}
			f.exec("UPDATE sessions SET conversation_id='bound'")
			f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day'")
			f.listServerTextOff(true)
			for range 5 {
				if pass() {
					t.Fatal("sound of a listed owner reached a recogniser")
				}
				f.want(session.Pending, route)
				if attempts, seconds := f.waiting(); attempts != 0 || seconds < 2800 || seconds > 4400 {
					t.Fatalf("attempts %d, next pass in %.0f s", attempts, seconds)
				}
				if pass() || f.deletes.Load() != 0 {
					t.Fatal("asked again before its pause, or its audio was deleted")
				}
				f.exec("UPDATE session_chunks SET ready_at=now()")
			}
			if got := audioMeter(t, reg, "omi_session_server_text_checks_total"); got["off"] != 5 || got["allow"] != 0 {
				t.Fatalf("checks: %v", got)
			}
			f.listServerTextOff(false)
			if !pass() {
				t.Fatal("an owner off the list still waits")
			}
		})
	}
}

// Not knowing whether the owner is listed is not a yes, but it parks nobody for an hour.
func TestUnreadableServerTextListSendsNothing(t *testing.T) {
	t.Parallel()
	for _, route := range []session.Route{session.GPU, session.Modulate} {
		t.Run(string(route), func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			vendor := &countingVendor{words: heardWords()}
			if route == session.GPU {
				f.admit()
			} else {
				f.admitVendor(route)
			}
			f.exec("UPDATE sessions SET conversation_id='bound'")
			f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day'")
			f.gpu.store.ReadServerTextOff = func(context.Context, docstore.Live) (bool, error) {
				return false, errors.New("fixture outage")
			}
			if route == session.GPU && len(f.pull()) > 0 {
				t.Fatal("leased without an answer")
			}
			if route != session.GPU && f.vendor(route, vendor) && vendor.sends > 0 {
				t.Fatal("sent without an answer")
			}
			if attempts, seconds := f.waiting(); attempts != 0 || seconds <= 0 || seconds > 125 {
				t.Fatalf("attempts %d, next pass in %.0f s", attempts, seconds)
			}
		})
	}
}

// The worker's wait can end while the list is read. The claim is saved by then, so the chunk must
// still reach the worker or go back to the queue.
func TestServerTextCheckOutlivesTheWorkersWait(t *testing.T) {
	f := newHandoverFixture(t)
	f.admit()
	f.exec("UPDATE sessions SET conversation_id='bound'")
	f.exec("UPDATE session_chunks SET received_at=now()-interval '1 day'")
	ctx, giveUp := context.WithCancel(t.Context())
	f.gpu.store.ReadServerTextOff = func(read context.Context, _ docstore.Live) (bool, error) {
		giveUp()
		select {
		case <-read.Done():
			return false, read.Err()
		case <-time.After(50 * time.Millisecond):
			return true, nil
		}
	}
	if leases, err := f.gpu.Pull(ctx, batch.PullRequest{Limit: 4, BackfillSlots: 4, MaxItemSeconds: 7200}); err != nil || len(leases) != 0 {
		t.Fatalf("leases %d, %v", len(leases), err)
	}
	if attempts, seconds := f.waiting(); attempts != 0 || seconds < 2800 {
		t.Fatalf("attempts %d, next pass in %.0f s", attempts, seconds)
	}
}

// The owner is listed between the grant and the send, or while the vendor listens.
func TestServerTextOffDuringAVendorCall(t *testing.T) {
	t.Parallel()
	for _, when := range []string{"before_post", "after_post"} {
		t.Run(when, func(t *testing.T) {
			t.Parallel()
			f := newHandoverFixture(t)
			f.admitVendor(session.Soniox)
			f.exec("UPDATE sessions SET conversation_id='bound'")
			sends := 0
			vendor := &deletingVendor{staging: f.gpu.store, send: func() { sends++; f.listServerTextOff(true) }}
			if when == "before_post" {
				read, reads := f.gpu.store.ReadServerTextOff, 0
				f.gpu.store.ReadServerTextOff = func(ctx context.Context, live docstore.Live) (bool, error) {
					if reads++; reads == 2 {
						f.listServerTextOff(true)
					}
					return read(ctx, live)
				}
			}
			leases, err := f.gpu.claimVendor(t.Context(), session.Soniox)
			if err != nil || len(leases) != 1 {
				t.Fatalf("claim: %v %v", leases, err)
			}
			if err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), leases[0], vendor); err != nil {
				t.Fatal(err)
			}
			if when == "before_post" {
				f.want(session.Pending, session.Soniox)
				if attempts, _ := f.waiting(); attempts != 0 || sends != 0 {
					t.Fatalf("attempts %d, sends %d", attempts, sends)
				}
				return
			}
			// The sound left before the owner was listed, so its text is kept, not paid for twice.
			if f.want(session.Complete, session.Soniox); sends != 1 {
				t.Fatalf("sends %d", sends)
			}
		})
	}
}
