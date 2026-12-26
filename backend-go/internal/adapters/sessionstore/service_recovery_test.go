package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Lose an authorized worker. The next claim must retain the server's decision.
func interruptWorker(t *testing.T, f coverFixture) {
	t.Helper()
	ctx := t.Context()
	claims, err := f.Claim(ctx, session.GPU, 1, 7200, time.Minute)
	if err != nil || len(claims) != 1 {
		t.Fatalf("claim: %v, got %d", err, len(claims))
	}
	err = f.queue.Tenant(ctx, claims[0].Chunk.UID, func(sc *queue.Scope) error {
		ok, authErr := f.Authorize(ctx, sc.Admitting(), claims[0].Chunk.Key, claims[0].Reservation())
		if authErr != nil || !ok {
			t.Fatalf("authorize: %t %v", ok, authErr)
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
			admitWithMetadata(t, f.Store, "owner", 1000, 40, `{"service_recovery":true,"compute_started":true,"allowance_waited":false,"attempt":8,"intro_receipt":"intro:2026-12"}`, claim)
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
			f.exec("UPDATE session_chunks SET service_recovery=NULL,allowance_waited=NULL")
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
	f.exec("UPDATE session_chunks SET allowance_waited=NULL,service_recovery=NULL")
	interruptWorker(t, f)
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
		t.Fatalf("unknown legacy release published %v, reserved %v", got, f.one(monthlyReserved))
	}
}

func TestServiceRecoveryReturnsIntroductoryDuration(t *testing.T) {
	for _, tc := range []struct {
		name         string
		enabled      bool
		used, speech float64
	}{{"shadow", false, 40, 30}, {"enabled", true, 0, 0}} {
		t.Run(tc.name, func(t *testing.T) {
			s, h := audioStore(t, time.Now().UTC())
			s.WaiveServiceRecovery = tc.enabled
			f := coverFixture{Store: s, t: t}
			admitWithMetadata(t, s, "new", 1000, 40, "{}", nil)
			interruptWorker(t, f)
			settleNext(t, s, "new", session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":30}`)})
			for range 2 {
				v := audioRequest(t, h, "new", "", 200)
				if float64(v.SecondsUsed) != tc.used || v.Allowance.Remaining == nil || float64(*v.Allowance.Remaining) != 18000-tc.used || speechOf(t, s, "new") != tc.speech {
					t.Fatalf("used %v, allowance %+v, published %v", v.SecondsUsed, v.Allowance, speechOf(t, s, "new"))
				}
			}
			if f.one("SELECT speech_seconds FROM owner_usage WHERE uid='new'") != 30 || f.one("SELECT paid_calls FROM owner_usage WHERE uid='new'") != 1 {
				t.Fatal("lost or duplicated gross usage")
			}
			for _, start := range []float64{5000, 12000, 20000} {
				admitWithMetadata(t, s, "new", start, 6000, "{}", nil)
			}
			if v := audioRequest(t, h, "new", "", 200); (v.Held == nil) != tc.enabled {
				t.Fatalf("after 18000 ordinary seconds, held %+v", v.Held)
			}
		})
	}
}

func TestServiceRecoveryReturnsOnlyOriginalIntroGrant(t *testing.T) {
	s, _ := audioStore(t, time.Date(2025, 1, 31, 23, 59, 0, 0, time.UTC))
	s.WaiveServiceRecovery = true
	f := coverFixture{Store: s, t: t}
	admitWithMetadata(t, s, "new", 1000, 50, "{}", nil)
	settleNext(t, s, "new", session.Result{SpeechSeconds: 10, Payload: []byte(`{"speech_seconds":10}`)})
	admitWithMetadata(t, s, "new", 1100, 40, `{"intro_receipt":"intro:2025-02"}`, nil)
	interruptWorker(t, f)
	s.Plans.Clock = clock.Fixed{T: time.Date(2025, 2, 1, 0, 1, 0, 0, time.UTC)}
	f.exec("INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES('new','intro:2025-02','2025-02','processing',60)")
	settleNext(t, s, "new", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if f.one("SELECT seconds FROM session_audio_reservations WHERE request_key='intro:2025-01'") != 10 || f.one("SELECT seconds FROM session_audio_reservations WHERE request_key='intro:2025-02'") != 60 {
		t.Fatal("returned the wrong duration or touched another month's grant")
	}
}

func TestServiceRecoveryMissingIntroCopy(t *testing.T) {
	s, _ := audioStore(t, time.Now().UTC())
	s.WaiveServiceRecovery = true
	f := coverFixture{Store: s, t: t}
	admitWithMetadata(t, s, "new", 1000, 50, "{}", nil)
	settleNext(t, s, "new", session.Result{SpeechSeconds: 10, Payload: []byte(`{"speech_seconds":10}`)})
	admitWithMetadata(t, s, "new", 1100, 40, "{}", nil)
	ctx := t.Context()
	claims, err := s.Claim(ctx, session.GPU, 1, 7200, time.Minute)
	if err != nil || len(claims) != 1 {
		t.Fatalf("claim: %d %v", len(claims), err)
	}
	if err = s.queue.Tenant(ctx, "new", func(sc *queue.Scope) error {
		for _, want := range []bool{true, false} {
			closed, e := s.CloseCopyGone(ctx, sc.Admitting(), claims[0])
			if e != nil || closed != want {
				t.Fatalf("close missing copy = %t %v, want %t", closed, e, want)
			}
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if got := f.one("SELECT sum(seconds) FROM session_audio_reservations WHERE request_key LIKE 'intro:%'"); got != 10 {
		t.Fatalf("intro balance charged %v after lost copy", got)
	}
}
