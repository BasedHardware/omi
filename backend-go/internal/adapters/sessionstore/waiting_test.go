package sessionstore

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func waitingFor(t *testing.T, s *Store, uid string, want map[string]float64) {
	t.Helper()
	got, err := s.OwnerWaiting(t.Context(), uid)
	if err != nil || !maps.Equal(got, want) {
		t.Fatalf("%s waits for %v, want %v: %v", uid, got, want, err)
	}
}

// Until a file is transcribed it can still cost its whole length. Then the receipt has its
// speech, and nothing waits.
func TestAFileWaitsWithItsLengthUntilTheReceiptHasItsSpeech(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}, "failed": {}, "other": {}})
	s.Plans.Clock = clock.System{}
	last := time.Now().UTC().AddDate(0, -1, 0).Format("2006-01")
	month := thisMonth()
	waitingFor(t, s, "o", map[string]float64{})
	admitWithMetadata(t, s, "o", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 600, Period: last})
	waitingFor(t, s, "o", map[string]float64{last: 100}) // the month it is charged in, not today's
	settleNext(t, s, "o", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)})
	waitingFor(t, s, "o", map[string]float64{})

	admitWithMetadata(t, s, "o", 2000, 100, `{}`, funded)
	admitWithMetadata(t, s, "o", 3000, 50, `{}`, funded)
	waitingFor(t, s, "o", map[string]float64{month: 150})
	if claims, err := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); err != nil || len(claims) != 1 {
		t.Fatalf("claim = %v, %v", claims, err)
	}
	waitingFor(t, s, "o", map[string]float64{month: 150}) // one is with a worker now
	waitingFor(t, s, "other", map[string]float64{})
}

func TestAFailedFileWaitsForNothing(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"failed": {}})
	admitWithMetadata(t, s, "failed", 1000, 100, `{}`, funded)
	settleNext(t, s, "failed", session.Result{Failed: true})
	waitingFor(t, s, "failed", map[string]float64{})
}

// What is never added to the receipt, or not before the owner has room for it, needs no room now.
func TestOnlyFilesThatWillBeChargedWait(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"byok": {}, "journal": {}, "cap": {}, "held": {}})
	s.Plans.Clock = clock.System{}
	admitWithMetadata(t, s, "byok", 1000, 100, `{"funding":"byok"}`, funded)
	admitWithMetadata(t, s, "journal", 1000, 100, `{"journal_content":"c"}`, funded)
	admitWithMetadata(t, s, "cap", 1000, 100, `{"hold_content":"c"}`, funded)
	admitWithMetadata(t, s, "held", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 0, Period: thisMonth()})
	for _, uid := range []string{"byok", "journal", "cap", "held"} {
		waitingFor(t, s, uid, map[string]float64{})
	}
	setDecision(t, s, "held", 600)
	if state, _ := processFor(t, s, "held", "press", time.Now()); state != "processing" {
		t.Fatalf("released %q", state)
	}
	waitingFor(t, s, "held", map[string]float64{thisMonth(): 100})
}

// A phone file that may repeat a recording is transcribed before anybody knows whether it
// costs anything. It waits with its speech, and stops when the check is over.
func TestAFileWhoseRepeatCheckIsOpenWaitsWithItsSpeech(t *testing.T) {
	f := newCoverFixture(t)
	live := recording(900, span{900, 1100})
	f.conversation("live", with(live, "record_units_landed_seal_at", nil))
	settlePhone(t, f, freshPhone)
	if got := speechOf(t, f.Store, "owner"); got != 0 {
		t.Fatalf("receipt = %v before the check, want 0", got)
	}
	waitingFor(t, f.Store, "owner", map[string]float64{thisMonth(): 30})
	f.exec(`UPDATE session_chunks SET settled_at=statement_timestamp()-interval '24 hours'`)
	f.DisableRepeatCheck = true
	f.exec(nextMinute)
	f.conversation("live", live)
	publishTogether(t, f, 0)
	waitingFor(t, f.Store, "owner", map[string]float64{})
}
