package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func recoveryClaim(t *testing.T, s *Store, route session.Route) Lease {
	t.Helper()
	leases, err := s.Claim(t.Context(), route, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %d %v", len(leases), err)
	}
	return leases[0]
}

func TestServiceRecoveryReplacedCopyCoveredTwice(t *testing.T) {
	for _, enabled := range []bool{false, true} {
		f := newCoverFixture(t)
		f.WaiveServiceRecovery = enabled
		f.SecondTranscriber = true
		f.Plans.Clock = clock.System{}
		ctx := t.Context()
		claim := &session.AllowanceClaim{Period: thisMonth(), Seconds: 600}
		admitWithMetadata(t, f.Store, "owner", 1000, 40, "{}", claim)
		for i, key := range []string{"first", "second"} {
			lease := recoveryClaim(t, f.Store, session.GPU)
			err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				ok, err := f.CloseCopyGone(ctx, sc.Admitting(), lease)
				if err != nil || !ok {
					t.Fatalf("close: %t %v", ok, err)
				}
				old := lease.Chunk.Object
				return f.Replaced(ctx, sc.Admitting(), lease.Chunk.Key, old, session.ObjectRef{URI: old.URI, Generation: old.Generation + 1})
			})
			if err != nil {
				t.Fatal(err)
			}
			if n := f.one(monthlyReserved); n != 0 {
				t.Errorf("lost copy %d still reserves %v", i, n)
			}
			got, err := f.ReleasePaid(ctx, "owner", key, claim, false)
			if err != nil || got.Reopened != 1 {
				t.Fatalf("release: %+v %v", got, err)
			}
			if n := f.one(monthlyReserved); n != 40 {
				t.Errorf("replacement %d reserves %v", i, n)
			}
		}
		settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)})
		want := 30.0
		if enabled {
			want = 0
		}
		if got := speechOf(t, f.Store, "owner"); got != want || f.one(monthlyReserved) != want || f.one(ownerSpeechTotal) != 30 {
			t.Errorf("enabled %t speech %v reserved %v gross %v", enabled, got, f.one(monthlyReserved), f.one(ownerSpeechTotal))
		}
	}
}

func TestServiceRecoveryLostBeforeAuthorization(t *testing.T) {
	f := newCoverFixture(t)
	f.WaiveServiceRecovery = true
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, "{}", &session.AllowanceClaim{Period: thisMonth(), Seconds: 600})
	recoveryClaim(t, f.Store, session.GPU)
	f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 hour' WHERE state='reserved'")
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 0 || f.one(monthlyReserved) != 0 || f.one(ownerSpeechTotal) != 30 {
		t.Fatalf("speech %v reserved %v gross %v", got, f.one(monthlyReserved), f.one(ownerSpeechTotal))
	}
}

func TestServiceRecoverySilentHandoverReturnsIntro(t *testing.T) {
	s, h := audioStore(t, time.Now().UTC())
	s.WaiveServiceRecovery = true
	f := coverFixture{Store: s, t: t}
	admitWithMetadata(t, s, "new", 1000, 40, "{}", nil)
	s.WaiveServiceRecovery = false // Silence must consume an already issued receipt.
	interruptWorker(t, f)
	lease := recoveryClaim(t, s, session.GPU)
	ctx := t.Context()
	if err := s.queue.Tenant(ctx, "new", func(sc *queue.Scope) error {
		a := sc.Admitting()
		if ok, err := s.Authorize(ctx, a, lease.Chunk.Key, lease.Reservation()); !ok || err != nil {
			t.Fatalf("authorize: %t %v", ok, err)
		}
		for _, want := range []bool{true, false} {
			if ok, err := s.HandoverGPU(ctx, a, lease.Chunk.Key, lease.Reservation(), 6, true, nil); err != nil || ok != want {
				t.Fatalf("handover: %t %v", ok, err)
			}
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if v := audioRequest(t, h, "new", "", 200); v.SecondsUsed != 0 || v.Allowance.Remaining == nil || *v.Allowance.Remaining != 18000 {
			t.Fatalf("silent recovery used %d", v.SecondsUsed)
		}
	}
}

// Only a receipt issued at admission can return an original reservation.
// Replacement is a new admission and follows its own switch value.
func TestServiceRecoveryIntroCopyAcrossSwitch(t *testing.T) {
	for _, tc := range []struct {
		first, replacement bool
		want               int
	}{{false, false, 80}, {false, true, 40}, {true, false, 40}, {true, true, 0}} {
		s, h := audioStore(t, time.Now().UTC())
		s.SecondTranscriber = true
		f := coverFixture{Store: s, t: t}
		admit := func(enabled bool) {
			s.WaiveServiceRecovery = enabled
			admitWithMetadata(t, s, "new", 1000, 40, "{}", nil)
			if got := f.one("SELECT count(*) FROM session_chunks WHERE intro_receipt IS NOT NULL"); (got == 1) != enabled {
				t.Fatalf("switch %t, receipts %v", enabled, got)
			}
		}
		ctx := t.Context()
		admit(tc.first)
		s.WaiveServiceRecovery = false
		lease := recoveryClaim(t, s, session.GPU)
		if err := s.queue.Tenant(ctx, "new", func(sc *queue.Scope) error {
			if ok, err := s.CloseCopyGone(ctx, sc.Admitting(), lease); !ok || err != nil {
				t.Fatalf("close: %t %v", ok, err)
			}
			return nil
		}); err != nil {
			t.Fatal(err)
		}
		admit(tc.replacement)
		s.WaiveServiceRecovery = false
		settleNext(t, s, "new", session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)})
		v := audioRequest(t, h, "new", "", 200)
		if int(v.SecondsUsed) != tc.want {
			t.Errorf("first %t replacement %t used %d, want %d", tc.first, tc.replacement, v.SecondsUsed, tc.want)
		}
	}
}
