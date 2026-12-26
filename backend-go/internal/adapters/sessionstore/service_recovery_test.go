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
	f.Plans.Clock = clock.System{}
	admitWithMetadata(t, f.Store, "owner", 1000, 40, `{}`, &session.AllowanceClaim{Period: thisMonth(), Seconds: 600})
	f.exec("UPDATE session_chunks SET service_recovery=false")
	interruptWorker(t, f)
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	if got := speechOf(t, f.Store, "owner"); got != 30 || f.one(monthlyReserved) != 30 {
		t.Fatalf("owner funded speech %v", got)
	}
}
