package sessionstore

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func waitingFor(t *testing.T, s *Store, uid string, want map[string]float64) {
	t.Helper()
	got, err := s.OwnerWaiting(t.Context(), uid, time.Now())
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

// What costs the owner nothing, or not before the owner asks for it or has minutes, needs no room now.
func TestOnlyFilesThatCanStillBeChargedWait(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"byok": {}, "record": {}, "journal": {}, "cap": {}, "held": {}})
	s.Plans.Clock = clock.System{}
	month := thisMonth()
	admitWithMetadata(t, s, "byok", 1000, 100, `{"funding":"byok"}`, funded)
	waitingFor(t, s, "byok", map[string]float64{})
	admitWithMetadata(t, s, "record", 1000, 100, `{}`, funded)
	for uid, change := range map[string]string{"byok": "ready_at='infinity'", "record": "kind='native_record'"} {
		for _, statement := range []string{`UPDATE session_chunks SET ` + change + ` WHERE uid=$1`, `INSERT INTO owner_usage(uid) VALUES ($1) ON CONFLICT DO NOTHING`} {
			if _, err := s.pool.Exec(t.Context(), statement, uid); err != nil {
				t.Fatal(err)
			}
		}
		if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ($1,'claim:'||$2::text,$2::text,'none',600),($1,'claimat:'||$2::text,$2::text,'none',$3) ON CONFLICT(uid,request_key) DO UPDATE SET seconds=excluded.seconds`,
			uid, month, float64(time.Now().Unix())); err != nil {
			t.Fatal(err)
		}
		waitingFor(t, s, uid, map[string]float64{})
	}
	for uid, metadata := range map[string]string{"journal": `{"journal_content":"c"}`, "cap": `{"hold_content":"c"}`} {
		admitWithMetadata(t, s, uid, 1000, 100, metadata, funded)
		waitingFor(t, s, uid, map[string]float64{month: 100})
	}
	admitWithMetadata(t, s, "held", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 0, Period: month})
	waitingFor(t, s, "held", map[string]float64{})
	setDecision(t, s, "held", 600)
	waitingFor(t, s, "held", map[string]float64{month: 100}) // Go may release it by itself now
	ageDecision := func(age time.Duration) {
		t.Helper()
		if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=$1 WHERE uid='held' AND request_key ~ '^claimat:'`, float64(time.Now().Add(-age).Unix())); err != nil {
			t.Fatal(err)
		}
	}
	ageDecision(claimTTL + 30*time.Second)
	waitingFor(t, s, "held", map[string]float64{month: 100}) // a release may be about to commit
	ageDecision(claimTTL + 2*time.Minute)
	waitingFor(t, s, "held", map[string]float64{})
	setDecision(t, s, "held", 600)
	if state, _ := processFor(t, s, "held", "press", time.Now()); state != "processing" {
		t.Fatalf("released %q", state)
	}
	waitingFor(t, s, "held", map[string]float64{month: 100})
}

// Held audio is charged to the month of the decision that releases it, a file without one to
// the month it came in.
func TestAFileWaitsInTheMonthItIsChargedTo(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"held": {}, "old": {}})
	s.Plans.Clock = clock.System{}
	last := time.Now().UTC().AddDate(0, -1, 0).Format("2006-01")
	admitWithMetadata(t, s, "held", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 50, Period: last})
	admitWithMetadata(t, s, "held", 3000, 70, `{}`, &session.AllowanceClaim{Seconds: 50, Period: last})
	if got := chunkSeconds(t, s, "held", true); got != 70 {
		t.Fatalf("held %v, want 70", got)
	}
	waitingFor(t, s, "held", map[string]float64{last: 170})
	admitWithMetadata(t, s, "old", 1000, 100, `{}`, funded)
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=received_at-interval '1 month' WHERE uid='old'`); err != nil {
		t.Fatal(err)
	}
	var received string
	if err := s.pool.QueryRow(t.Context(), `SELECT to_char(received_at AT TIME ZONE 'UTC','YYYY-MM') FROM session_chunks WHERE uid='old'`).Scan(&received); err != nil {
		t.Fatal(err)
	}
	waitingFor(t, s, "old", map[string]float64{received: 100})
}

// follow notes both numbers, in the order a caller reads them, each time it is called. What it
// returns fails the test when one of those sums was less than the month cost in the end.
func follow(t *testing.T, s *Store, uid string) (look, done func()) {
	t.Helper()
	month := thisMonth()
	var sums []float64
	look = func() {
		t.Helper()
		waiting, err := s.OwnerWaiting(t.Context(), uid, time.Now())
		if err != nil {
			t.Fatal(err)
		}
		sums = append(sums, waiting[month]+speechOf(t, s, uid))
	}
	return look, func() {
		t.Helper()
		waitingFor(t, s, uid, map[string]float64{})
		cost := speechOf(t, s, uid)
		for i, sum := range sums {
			if sum < cost {
				t.Fatalf("look %d saw %v of the %v seconds", i, sum, cost)
			}
		}
	}
}

func TestAReleaseBySettlingIsSeenBeforeItHappens(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	admit := func(start, length float64, allowed int64) {
		admitWithMetadata(t, s, "o", start, length, `{}`, &session.AllowanceClaim{Seconds: allowed, Period: thisMonth()})
	}
	spoke := func(seconds float64) {
		settleNext(t, s, "o", session.Result{SpeechSeconds: seconds, Payload: []byte(`{"speech_seconds":1}`)})
	}
	admit(1000, 600, 600)
	admit(5000, 300, 600) // held
	admit(9000, 100, 980) // 280 left, 300 do not fit
	look, done := follow(t, s, "o")
	look()
	spoke(590)
	look()
	if got := chunkSeconds(t, s, "o", true); got != 300 {
		t.Fatalf("held %v, want 300", got)
	}
	spoke(50) // 340 left: released
	look()
	if got := chunkSeconds(t, s, "o", true); got != 0 {
		t.Fatalf("held %v, want 0", got)
	}
	spoke(300)
	done()
}

// The read of the receipt itself ends a repeat check, which gives seconds back and releases.
func TestAReleaseByReadingTheReceiptIsSeenBeforeItHappens(t *testing.T) {
	f := newCoverFixture(t)
	live := recording(900, span{900, 1100})
	f.conversation("live", with(live, "record_units_landed_seal_at", nil))
	settlePhone(t, f, freshPhone)
	admitWithMetadata(t, f.Store, "owner", 5000, 100, `{}`, &session.AllowanceClaim{Seconds: 30, Period: thisMonth()})
	setDecision(t, f.Store, "owner", 120) // 90 left while the phone file keeps its 30
	f.conversation("live", live)
	f.exec(nextMinute)
	look, done := follow(t, f.Store, "owner")
	look()
	if got := chunkSeconds(t, f.Store, "owner", true); got != 0 {
		t.Fatalf("held %v after the receipt was read, want 0", got)
	}
	look()
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 100, Payload: []byte(`{"speech_seconds":1}`)})
	done()
}

// A file another transcriber takes over, or whose reply is saved but not counted yet, still waits.
func TestAFileWaitsThroughAHandoverAndASavedReply(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock, s.SecondTranscriber = clock.System{}, true
	admitWithMetadata(t, s, "o", 1000, 100, `{}`, funded)
	whole := map[string]float64{thisMonth(): 100}
	run := func(route session.Route, finish func(queue.Admitting, Lease) error) {
		t.Helper()
		leases, err := s.Claim(t.Context(), route, 1, 7200, time.Minute)
		if err != nil || len(leases) != 1 {
			t.Fatalf("claimed %d %s chunks: %v", len(leases), route, err)
		}
		if err := s.queue.Tenant(t.Context(), "o", func(sc *queue.Scope) error {
			a, l := sc.Admitting(), leases[0]
			if granted, err := s.Authorize(t.Context(), a, l.Chunk.Key, l.Reservation()); err != nil || !granted {
				t.Fatalf("authorize = %t, %v", granted, err)
			}
			return finish(a, l)
		}); err != nil {
			t.Fatal(err)
		}
		waitingFor(t, s, "o", whole)
	}
	run(session.GPU, func(a queue.Admitting, l Lease) error {
		handed, err := s.HandoverGPU(t.Context(), a, l.Chunk.Key, l.Reservation(), 1, true, []session.SpeechSpan{{Start: 0, End: 100}})
		if !handed {
			t.Fatal("the file was not handed over")
		}
		return err
	})
	run(session.Modulate, func(a queue.Admitting, l Lease) error {
		return s.RecordVendorReceipt(t.Context(), a, l.Chunk.Key, l.Reservation(),
			session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":1}`)})
	})
	if changed, err := s.ReplayVendorReceipt(t.Context(), session.Modulate); err != nil || !changed {
		t.Fatalf("replayed %t: %v", changed, err)
	}
	waitingFor(t, s, "o", map[string]float64{})
	if got := speechOf(t, s, "o"); got != 30 {
		t.Fatalf("receipt = %v, want 30", got)
	}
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
