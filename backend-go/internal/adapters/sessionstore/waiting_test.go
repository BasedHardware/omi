package sessionstore

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func lastMonth() string {
	now := time.Now().UTC()
	return now.AddDate(0, 0, -now.Day()).Format("2006-01")
}

// awayFromTheEdge keeps the month before and the one after out of the answer.
func awayFromTheEdge(now time.Time) time.Time {
	now = now.UTC()
	start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	if first := start.Add(waitingLate); now.Before(first) {
		return first
	}
	if last := start.AddDate(0, 1, 0).Add(-waitingKept - time.Second); now.After(last) {
		return last
	}
	return now
}

func waitingFor(t *testing.T, s *Store, uid string, want map[string]float64) {
	t.Helper()
	got, err := s.OwnerWaiting(t.Context(), uid, awayFromTheEdge(time.Now()))
	if err != nil || !maps.Equal(got, want) {
		t.Fatalf("%s waits for %v, want %v: %v", uid, got, want, err)
	}
}

// Until a file is transcribed it can still cost its whole length. Then the receipt has its
// speech, and nothing waits.
func TestAFileWaitsWithItsLengthUntilTheReceiptHasItsSpeech(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}, "other": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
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

// What costs the owner nothing needs no room, held or not.
func TestOnlyFilesThatCanStillBeChargedWait(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"byok": {}, "record": {}, "cap": {}})
	s.Plans.Clock = clock.System{}
	change := func(uid, set string) {
		t.Helper()
		if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET `+set+` WHERE uid=$1`, uid); err != nil {
			t.Fatal(err)
		}
	}
	for uid, set := range map[string]string{"byok": `metadata='{"funding":"byok"}'`, "record": "kind='native_record'"} {
		admitWithMetadata(t, s, uid, 1000, 100, `{}`, funded)
		change(uid, set)
		waitingFor(t, s, uid, map[string]float64{})
		change(uid, "ready_at='infinity'")
		waitingFor(t, s, uid, map[string]float64{})
	}
	// Python charges it to the month it was held in, also when it goes later.
	admitWithMetadata(t, s, "cap", 1000, 100, `{"hold_content":"c","hold_period":"`+lastMonth()+`"}`, funded)
	waitingFor(t, s, "cap", map[string]float64{lastMonth(): 100})
	change("cap", "ready_at='infinity'")
	waitingFor(t, s, "cap", map[string]float64{lastMonth(): 100})
}

// Any decision for this month may release a held file. One for another month only while it is current.
func TestAHeldFileWaitsInEveryMonthItCanBeReleasedIn(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"held": {}, "other": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
	admitWithMetadata(t, s, "other", 1000, 5, `{}`, &session.AllowanceClaim{Seconds: 600, Period: last})
	admitWithMetadata(t, s, "held", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 0, Period: last})
	if got := chunkSeconds(t, s, "held", true); got != 100 {
		t.Fatalf("held %v, want 100", got)
	}
	both := map[string]float64{last: 100, month: 100}
	waitingFor(t, s, "held", both)
	// The seconds of a decision are no time, however many they are.
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=$1 WHERE uid='held' AND request_key ~ '^claim:'`, fundedSeconds); err != nil {
		t.Fatal(err)
	}
	for _, c := range []struct {
		age  time.Duration
		want map[string]float64
	}{
		{waitingLate - time.Minute, both}, // a release may be about to commit
		{waitingLate + 2*time.Hour, map[string]float64{month: 100}},
	} {
		if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=$1 WHERE uid='held' AND request_key ~ '^claimat:'`, float64(awayFromTheEdge(time.Now()).Add(-c.age).Unix())); err != nil {
			t.Fatal(err)
		}
		waitingFor(t, s, "held", c.want)
	}
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=0 WHERE uid='held' AND request_key ~ '^claimat:'`); err != nil {
		t.Fatal(err)
	}
	// Early in a month, Python's last answer may still be for the one before. Its own month stays:
	// a funded release names none.
	start := time.Date(2027, 3, 1, 0, 0, 0, 0, time.UTC)
	for now, want := range map[time.Time]map[string]float64{
		start.Add(-10 * time.Minute): {month: 100, "2027-02": 100},
		start.Add(-2 * time.Minute):  {month: 100, "2027-02": 100, "2027-03": 100}, // the caller may still use it in March
		start.Add(50 * time.Minute):  {month: 100, "2027-02": 100, "2027-03": 100},
		start.Add(70 * time.Minute):  {month: 100, "2027-03": 100},
	} {
		got, err := s.OwnerWaiting(t.Context(), "held", now)
		if err != nil || !maps.Equal(got, want) {
			t.Fatalf("at %s it waits for %v, want %v: %v", now, got, want, err)
		}
	}
}

// Python signed the upload before anybody asked, and the last decision before it is old.
func TestAHeldFileIsSeenBeforeAnUploadReleasesIt(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	admitWithMetadata(t, s, "o", 1000, 300, `{}`, &session.AllowanceClaim{Seconds: 0, Period: thisMonth()})
	setDecision(t, s, "o", 0)
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=seconds-3600 WHERE request_key ~ '^claimat:'`); err != nil {
		t.Fatal(err)
	}
	waitingFor(t, s, "o", map[string]float64{thisMonth(): 300})
	admitWithMetadata(t, s, "o", 5000, 10, `{}`, &session.AllowanceClaim{Seconds: 600, Period: thisMonth()})
	if got := chunkSeconds(t, s, "o", true); got != 0 {
		t.Fatalf("held %v, want 0", got)
	}
	waitingFor(t, s, "o", map[string]float64{thisMonth(): 310})
}

// Held audio is charged to the month of the decision that releases it, a file without one to
// the month it came in.
func TestAFileWaitsInTheMonthItIsChargedTo(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"held": {}, "old": {}})
	s.Plans.Clock = clock.System{}
	last := lastMonth()
	admitWithMetadata(t, s, "held", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 50, Period: last})
	admitWithMetadata(t, s, "held", 3000, 70, `{}`, &session.AllowanceClaim{Seconds: 50, Period: last})
	if got := chunkSeconds(t, s, "held", true); got != 70 {
		t.Fatalf("held %v, want 70", got)
	}
	waitingFor(t, s, "held", map[string]float64{last: 170, thisMonth(): 70})
	admitWithMetadata(t, s, "old", 1000, 100, `{}`, funded)
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=received_at-interval '31 days' WHERE uid='old'`); err != nil {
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
		waiting, err := s.OwnerWaiting(t.Context(), uid, awayFromTheEdge(time.Now()))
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
	// A transcribed file is not held any more, whatever is left of its hold.
	f.exec(`UPDATE session_chunks SET ready_at='infinity',metadata=metadata||'{"speech_due":true,"free_period":"2026-01"}'::jsonb`)
	waitingFor(t, f.Store, "owner", map[string]float64{"2026-01": 30})
}

// A release for an owner who is funded by then names no month: the file goes to its own.
func TestAHeldFileOfAnEarlierMonthIsSeenBeforeAFundedRelease(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.exec(`UPDATE session_chunks SET received_at=received_at-interval '31 days'`)
	var own string
	if err := f.pool.QueryRow(t.Context(), `SELECT to_char(received_at AT TIME ZONE 'UTC','YYYY-MM') FROM session_chunks`).Scan(&own); err != nil {
		t.Fatal(err)
	}
	waitingFor(t, f.Store, "owner", map[string]float64{own: 40, thisMonth(): 40})
	if got := f.release("payment", fullCover, false); got.Chunks != 1 {
		t.Fatalf("release = %+v", got)
	}
	waitingFor(t, f.Store, "owner", map[string]float64{own: 40})
	f.transcribe(30)
	waitingFor(t, f.Store, "owner", map[string]float64{})
	all, _, _, err := f.OwnerSpeech(t.Context(), "owner")
	if err != nil || !maps.Equal(all, map[string]float64{own: 30}) {
		t.Fatalf("charged %v: %v", all, err)
	}
}

// A scheduled job reopens a file whose hold ran out, while its copy is kept, into the month of
// that day's decision.
func TestAFileWhoseHoldRanOutWaitsUntilItCannotBeReopened(t *testing.T) {
	f := newCoverFixture(t)
	f.DisableRepeatCheck = true
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`UPDATE session_chunks SET received_at=received_at-interval '31 days'`)
	stored := func(age string) {
		t.Helper()
		f.exec(`UPDATE session_chunks SET object_generation=1000000*extract(epoch FROM statement_timestamp()-$1::text::interval)`, age)
	}
	stored("14 days")
	waitingFor(t, f.Store, "owner", map[string]float64{})
	stored("1 hour")
	look, done := follow(t, f.Store, "owner")
	look()
	got, err := f.ReleasePaid(t.Context(), "owner", "payment", &session.AllowanceClaim{Seconds: 90, Period: thisMonth()}, false)
	if err != nil || got.Reopened != 1 {
		t.Fatalf("release = %+v, %v", got, err)
	}
	look()
	f.transcribe(30)
	done()
	if cost := speechOf(t, f.Store, "owner"); cost != 30 {
		t.Fatalf("this month cost %v, want 30", cost)
	}
}

// Python charges what it held over the cap in one go, once the last file of it is done.
func TestFilesPythonChargesWaitUntilAWhileAfterTheLastOne(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}, "other": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
	hold := func(content string) string { return `{"hold_content":"` + content + `","hold_period":"` + last + `"}` }
	settled := func(start float64, ago time.Duration) {
		t.Helper()
		at := awayFromTheEdge(time.Now()).Add(-ago)
		if tag, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET settled_at=$1 WHERE uid='o' AND capture_start_s=$2`, at, start); err != nil || tag.RowsAffected() != 1 {
			t.Fatalf("%d rows: %v", tag.RowsAffected(), err)
		}
	}
	done := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)}
	admitWithMetadata(t, s, "o", 1000, 100, hold("two files"), funded)
	settleNext(t, s, "o", done)
	settled(1000, 9*time.Hour)
	waitingFor(t, s, "o", map[string]float64{})
	admitWithMetadata(t, s, "o", 5000, 200, hold("two files"), funded)
	waitingFor(t, s, "o", map[string]float64{last: 230})
	settleNext(t, s, "o", done)
	settled(5000, 30*time.Minute)
	waitingFor(t, s, "o", map[string]float64{last: 60})
	settled(5000, waitingLate+30*time.Minute)
	// Another hold, an ordinary file and another owner do not keep it.
	admitWithMetadata(t, s, "o", 9000, 7, hold("another"), funded)
	admitWithMetadata(t, s, "o", 13000, 5, `{}`, funded)
	admitWithMetadata(t, s, "other", 1000, 3, hold("two files"), funded)
	waitingFor(t, s, "o", map[string]float64{last: 7, month: 5})
	// One more file of it does, also while a worker has it.
	admitWithMetadata(t, s, "o", 17000, 40, hold("two files"), funded)
	waitingFor(t, s, "o", map[string]float64{last: 107, month: 5})
	for range 4 {
		if claims, err := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); err != nil || len(claims) != 1 {
			t.Fatalf("claim = %v, %v", claims, err)
		}
	}
	waitingFor(t, s, "o", map[string]float64{last: 107, month: 5})
}
