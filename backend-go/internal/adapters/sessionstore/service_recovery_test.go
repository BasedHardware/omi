package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Lose an authorized worker twice. The next claim must retain the server's decision.
func interruptWorker(t *testing.T, f coverFixture) {
	t.Helper()
	ctx := t.Context()
	claims, err := f.Claim(ctx, session.GPU, 1, 7200, time.Minute)
	if err != nil || len(claims) != 1 {
		t.Fatalf("claim: %v, got %d", err, len(claims))
	}
	err = f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		ok, err := f.Authorize(ctx, sc.Admitting(), claims[0].Chunk.Key, claims[0].Reservation())
		if err != nil || !ok {
			t.Fatalf("authorize: %t %v", ok, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	f.exec("UPDATE session_chunks SET lease_until=clock_timestamp() WHERE state='reserved'")
	if err = f.ExpireAuthorized(ctx, 6); err != nil {
		t.Fatal(err)
	}
	f.exec("UPDATE session_chunks SET ready_at=clock_timestamp() WHERE state='pending'")
}

func TestServiceRecoveryPreservesOrdinaryCharges(t *testing.T) {
	for _, metadata := range []string{`{}`, freshPhone} {
		t.Run(metadata, func(t *testing.T) {
			f := newCoverFixture(t)
			f.WaiveServiceRecovery = true
			f.Plans.Clock = clock.System{}
			claim := &session.AllowanceClaim{Period: thisMonth(), Seconds: 600}
			speech := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)}
			// Untrusted metadata cannot waive this ordinary sibling.
			admitWithMetadata(t, f.Store, "owner", 1000, 40, `{"service_recovery":true}`, claim)
			settleNext(t, f.Store, "owner", speech)
			if got := speechOf(t, f.Store, "owner"); got != 30 {
				t.Fatalf("ordinary charged %v", got)
			}
			admitWithMetadata(t, f.Store, "owner", 1041, 40, metadata, claim)
			interruptWorker(t, f)
			interruptWorker(t, f)
			settleNext(t, f.Store, "owner", speech)
			for range 2 {
				if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 || f.one(dueCount) != 0 {
					t.Fatalf("speech %v reserved %v deferred %v", got, f.one(monthlyReserved), f.one(dueCount))
				}
			}
			if f.one("SELECT count(*) FROM session_chunks WHERE service_recovery AND speech_seconds=30 AND result_revision IS NOT NULL") != 1 {
				t.Fatal("recovery lost speech or publication")
			}
		})
	}
}

func TestServiceRecoveryKeepsOwnerFundedDecisions(t *testing.T) {
	f := newCoverFixture(t)
	f.WaiveServiceRecovery = true
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, `{}`, &session.AllowanceClaim{Period: thisMonth(), Seconds: 600})
	f.exec("UPDATE session_chunks SET service_recovery=false")
	interruptWorker(t, f)
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
		t.Fatalf("owner funded speech %v", got)
	}
}

func TestServiceRecoveryResendWithoutServerFailure(t *testing.T) {
	f := newCoverFixture(t)
	f.WaiveServiceRecovery = true
	f.Plans.Clock = clock.System{}
	claim := &session.AllowanceClaim{Period: thisMonth(), Seconds: 600}
	for range 2 {
		admitWithMetadata(t, f.Store, "owner", 1000, 40, `{}`, claim)
	}
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
		t.Fatalf("ordinary retry published %v, reserved %v", got, f.one(monthlyReserved))
	}
}

func TestServiceRecoveryShadowKeepsRepeatReservation(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	claim := &session.AllowanceClaim{Period: thisMonth(), Seconds: 600}
	speech := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)}
	admitWithMetadata(t, f.Store, "owner", 300, 40, `{}`, claim)
	settleNext(t, f.Store, "owner", speech)
	admitWithMetadata(t, f.Store, "owner", 1000, 40, freshPhone, claim)
	interruptWorker(t, f)
	f.conversation("live", recording(900, span{900, 1100}))
	settleNext(t, f.Store, "owner", speech)
	if f.one(dueCount) != 1 || f.one(monthlyReserved) != 60 || f.one("SELECT count(*) FROM session_chunks WHERE service_recovery") != 1 {
		t.Fatal("shadow mode changed the ordinary deferred debit")
	}
	f.WaiveServiceRecovery = true
	f.exec(nextMinute)
	for range 2 {
		if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
			t.Fatalf("repeat consumed another file's allowance: speech %v reserved %v", got, f.one(monthlyReserved))
		}
	}
}

func TestServiceRecoveryProtectsHoldAtAdmission(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, `{}`, &session.AllowanceClaim{Period: thisMonth(), Seconds: 0})
	if f.one("SELECT count(*) FROM session_chunks WHERE service_recovery IS FALSE AND allowance_deadline IS NOT NULL") != 1 {
		t.Fatal("legacy release could lose the exhausted allowance decision")
	}
}

func TestServiceRecoveryExistingHoldsKeepTheirCharge(t *testing.T) {
	for _, mode := range []string{"held", "covered"} {
		t.Run(mode, func(t *testing.T) {
			f := newCoverFixture(t)
			f.WaiveServiceRecovery = true
			f.Plans.Clock = clock.System{}
			admitWithMetadata(t, f.Store, "owner", 1000, 40, `{}`, &session.AllowanceClaim{Period: thisMonth(), Seconds: 0})
			// An allowance hold created before the migration has no decision.
			f.exec("UPDATE session_chunks SET service_recovery=NULL,recovery_eligible=NULL")
			if mode == "held" {
				f.exec(releaseHeldSQL, "owner", false, 600., int64(0), 0., thisMonth(), nil)
			} else {
				f.exec(releaseCoveredSQL, "owner", []string{string(clipKey(1000))}, []float64{0}, int64(0), thisMonth())
			}
			f.exec("INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES('owner',$1,$2,'processing',40)", grantKey+thisMonth(), thisMonth())
			if f.one("SELECT count(*) FROM session_chunks WHERE service_recovery IS FALSE") != 1 {
				t.Fatal("release did not preserve the legacy hold")
			}
			interruptWorker(t, f)
			settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
			if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
				t.Fatalf("hold lost its billing decision: published %v reserved %v", got, f.one(monthlyReserved))
			}
		})
	}
}

func TestServiceRecoveryUnknownLegacyAdmissionKeepsOriginalTerms(t *testing.T) {
	f := newCoverFixture(t)
	f.WaiveServiceRecovery = true
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, `{"recovery_eligible":true}`, &session.AllowanceClaim{Period: thisMonth(), Seconds: 600})
	f.exec("UPDATE session_chunks SET recovery_eligible=NULL,service_recovery=NULL")
	interruptWorker(t, f)
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
		t.Fatalf("unknown legacy release published %v, reserved %v", got, f.one(monthlyReserved))
	}
}
