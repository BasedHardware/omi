package sessionstore

import (
	"context"
	"errors"
	"math"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// heldFixture is a free owner whose audio is held, over a Firestore that counts the
// conversation rows it reads and can stall at one of them.
type heldFixture struct {
	coverFixture
	reads, stallAt, missed *int
}

func newHeldFixture(t *testing.T) heldFixture {
	t.Helper()
	f := heldFixture{newCoverFixture(t), new(int), new(int), new(int)}
	f.compareLimit = time.Minute
	f.docs = docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, count int) {
			if collection != "users/conversations" {
				return
			}
			if *f.reads += count; *f.reads == *f.stallAt {
				time.Sleep(releaseRead + 100*time.Millisecond)
				f.compareLimit = time.Minute
			}
		},
		Write: func(string, string, string) {},
	})
	for _, uid := range []string{"owner", "neighbour"} {
		if _, err := f.docs.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
	}
	f.Plans.Docs = f.docs.Store
	f.observeReleaseFailed = func() { *f.missed++ }
	return f
}

// stall makes the next look-up run out of time at its nth conversation.
func (f heldFixture) stall(n int) {
	*f.stallAt = *f.reads + n
	f.compareLimit = releaseRead
}

func (f heldFixture) hold(starts ...float64) {
	f.t.Helper()
	for _, start := range starts {
		admitRecording(f.t, f.Store, "owner", start, 40)
	}
}

// upload is an upload of one second while the owner has left seconds after it.
func (f heldFixture) upload(start float64, left int64) {
	f.t.Helper()
	admitClaimed(f.t, f.Store, "owner", start, 1, metered(left+1))
}

// press is the owner's Process button while the owner has left seconds.
func (f heldFixture) press(key string, left float64) string {
	f.t.Helper()
	f.exec(`DELETE FROM session_audio_reservations WHERE request_key ~ '^claim(at)?:'`)
	storeDecision(f.t, f.Store, "owner", left, f.Plans.Clock.Now())
	state, _ := processFor(f.t, f.Store, "owner", key, f.Plans.Clock.Now())
	return state
}

// is checks what became of the owner's audio held at each time.
func (f heldFixture) is(when string, want map[float64]string) {
	f.t.Helper()
	rows, err := f.pool.Query(f.t.Context(), `SELECT capture_start_s,CASE
 WHEN state='failed' AND metadata->'already_recorded'='40'::jsonb AND settled_at>=allowance_deadline AND object_uri IS NOT NULL
  AND staging_purge_at IS NULL AND NOT metadata ? 'free_period' THEN 'aside'
 WHEN state='pending' AND ready_at='infinity' AND allowance_deadline IS NOT NULL AND NOT COALESCE(metadata ? 'already_recorded',false) THEN 'held'
 WHEN state='pending' AND ready_at<'infinity' AND allowance_deadline IS NULL AND metadata->'free_reserved'='40'::jsonb THEN 'released'
 ELSE state END FROM session_chunks WHERE uid='owner' AND capture_end_s-capture_start_s=40`)
	if err != nil {
		f.t.Fatal(err)
	}
	got := map[float64]string{}
	var start float64
	var state string
	if _, err = pgx.ForEachRow(rows, []any{&start, &state}, func() error { got[start] = state; return nil }); err != nil {
		f.t.Fatal(err)
	}
	for start, state := range want {
		if got[start] != state {
			f.t.Fatalf("%s: audio at %v is %s, want %s (%v)", when, start, got[start], state, got)
		}
	}
}

func TestAFreeMonthSkipsRepeatsAndSpendsTheSecondsOnTheNextFile(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.hold(1000, 2000, 3000, 4000)
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	// Another owner's recording proves nothing.
	if _, err := f.docs.Raw.Doc("users/neighbour/conversations/c").Set(t.Context(), recording(2000, span{2000, 2040})); err != nil {
		t.Fatal(err)
	}
	f.upload(90000, 80)
	want := map[float64]string{1000: "aside", 2000: "released", 3000: "released", 4000: "held"}
	f.is("first upload", want)
	if used := f.one(monthlyReserved); used != 81 {
		t.Fatalf("reserved %v, want the upload and two files", used)
	}
	f.upload(90000, 80) // sent again
	f.is("replay", want)
	if n := f.one(`SELECT count(*) FROM session_chunks WHERE uid='neighbour' AND ready_at='infinity'`); n != 1 {
		t.Fatal("touched the neighbour")
	}
	// Each has one second of speech, so settling gives back enough for the last file.
	if n := f.transcribe(1); n != 4 || f.one(ownerSpeechTotal) != 4 {
		t.Fatalf("transcribed %d files, metered %v", n, f.one(ownerSpeechTotal))
	}
	f.is("after settling", map[float64]string{1000: "aside", 2000: "complete", 3000: "complete", 4000: "complete"})
	if *f.missed != 0 {
		t.Fatalf("missed %d", *f.missed)
	}
}

// The seconds a settled file gives back go to held audio too, on every path that settles.
func TestSettlingSkipsRepeats(t *testing.T) {
	for name, settle := range map[string]func(heldFixture){
		"settled": func(f heldFixture) {
			settleNext(f.t, f.Store, "owner", session.Result{SpeechSeconds: 50, Payload: []byte(`{}`)})
		},
		"recovered": func(f heldFixture) {
			f.exec(`UPDATE session_chunks SET state='reserved',route='soniox',reservation='r',reserved_at=now(),authorized_at=now(),lease_until=now(),
 result='{}',speech_seconds=50,paid=true WHERE capture_start_s=90000`)
			if done, err := f.ReplayVendorReceipt(f.t.Context(), session.Soniox); err != nil || !done {
				f.t.Fatal(done, err)
			}
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHeldFixture(t)
			f.conversation("live", recording(1000, span{1000, 1040}))
			admitClaimed(t, f.Store, "owner", 90000, 100, metered(100))
			f.hold(1000, 2000)
			settle(f)
			f.is("settled", map[float64]string{1000: "aside", 2000: "released"})
			if used := f.one(monthlyReserved); used != 90 {
				t.Fatalf("reserved %v, want 50 used and 40 released", used)
			}
		})
	}
}

func TestTheButtonSkipsRepeatsAndSpendsTheSecondsOnTheNextFile(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(4000, span{4000, 4040}))
	f.hold(1000, 2000, 3000, 4000)
	for range 2 { // the second is a replay of the key
		if state := f.press("press", 80); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("press", map[float64]string{1000: "held", 2000: "released", 3000: "released", 4000: "aside"}) // newest first
		if used := f.one(monthlyReserved); used != 80 {
			t.Fatalf("reserved %v", used)
		}
	}
	if state := f.press("later", 0); state != "capped" {
		t.Fatalf("no seconds left = %s", state)
	}
}

func TestTheButtonAnswersNoneWhenEverythingWasThere(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 2040}))
	f.hold(1000, 2000)
	if state := f.press("press", 80); state != "none" || f.one(monthlyReserved) != 0 {
		t.Fatalf("answer = %s, reserved %v", state, f.one(monthlyReserved))
	}
	f.is("press", map[float64]string{1000: "aside", 2000: "aside"})
	f.hold(5000)
	if state := f.press("press", 80); state != "none" {
		t.Fatalf("replay = %s", state)
	}
	f.is("replay", map[float64]string{5000: "held"})
}

// What was not compared in time stays held, a guessed time or an Android phone needs no comparison, and nothing fails.
func TestAudioThatCouldNotBeComparedStaysHeld(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("older", recording(500, span{500, 600}))
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.hold(1000, 2000, 3000, 4000)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}' WHERE capture_start_s=3000`)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"android_0123abcd"}' WHERE capture_start_s=4000`)
	f.stall(1)
	f.upload(90000, 160)
	f.is("upload", map[float64]string{1000: "held", 2000: "held", 3000: "released", 4000: "released"})
	if *f.missed != 1 {
		t.Fatalf("missed %d", *f.missed)
	}
	f.stall(1)
	if state := f.press("press", 200); state != "waiting_choice" {
		t.Fatalf("answer = %s", state)
	}
	f.is("press", map[float64]string{1000: "held", 2000: "held"})
	if state := f.press("press", 200); state != "processing" { // the same key is judged afresh
		t.Fatalf("retry = %s", state)
	}
	f.is("retry", map[float64]string{1000: "aside", 2000: "released"})
}

// The seconds an older file needs do not go to a later one while the older is not compared yet.
func TestAudioThatWasNotComparedKeepsItsPlace(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("older", recording(500, span{500, 600}))
	f.hold(1000, 2000)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}' WHERE capture_start_s=2000`)
	f.stall(1)
	f.upload(90000, 40)
	f.is("upload", map[float64]string{1000: "held", 2000: "held"})
	f.upload(91000, 41)
	f.is("next upload", map[float64]string{1000: "released", 2000: "held"})
}

// A look-up that runs out of time still settles the audio it got to.
func TestATimeoutKeepsWhatWasRead(t *testing.T) {
	const later = 10 * 86400.0
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.conversation("later", recording(later, span{later, later + 40}))
	f.hold(1000, later)
	f.stall(2)
	f.upload(90000, 200)
	f.is("first", map[float64]string{1000: "aside", later: "held"})
	f.upload(91000, 200)
	f.is("second", map[float64]string{later: "aside"})
}

// More audio than one call compares: each call gets further, in the order its path releases.
func TestHeldAudioIsComparedInTheOrderOfTheRelease(t *testing.T) {
	const day = 86400.0
	const n = recordedWindows + 2
	first, second, last := day, 2*day, n*day
	crowded := func(t *testing.T) heldFixture {
		t.Helper()
		f := newHeldFixture(t)
		for i := range n {
			f.hold(float64(i+1) * day)
		}
		f.conversation("last", recording(last, span{last, last + 40}))
		return f
	}
	t.Run("own minutes, oldest first", func(t *testing.T) {
		f := crowded(t)
		storeDecision(t, f.Store, "owner", 40*n, f.Plans.Clock.Now())
		for _, want := range []map[float64]string{
			{first: "released", last - 2*day: "released", last - day: "held", last: "held"},
			{last - day: "released", last: "aside"},
		} {
			if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				f.releaseCompared(t.Context(), sc.Admitting(), uploadRead)
				return nil
			}); err != nil {
				t.Fatal(err)
			}
			f.is("release", want)
		}
	})
	t.Run("button, newest first", func(t *testing.T) {
		f := crowded(t)
		if state := f.press("press", 40); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("press", map[float64]string{first: "held", second: "held", last - 2*day: "held", last - day: "released", last: "aside"})
		if state := f.press("rest", 40*n); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("rest", map[float64]string{first: "released", second: "released"})
	})
}

// The newest audio always gets an answer from the button, however many recordings are around it.
func TestACrowdedHalfDayDoesNotBlockTheButton(t *testing.T) {
	f := newHeldFixture(t)
	f.crowd(100000, recordedReads+5)
	f.hold(102000, 900000)
	for _, want := range []map[float64]string{{102000: "held", 900000: "released"}, {102000: "released"}} {
		if state := f.press(want[102000], 40); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("press", want)
		f.exec(`DELETE FROM session_audio_reservations WHERE request_key LIKE 'monthly:%'`)
	}
}

// Uploads are frequent, so the owner's recordings are read only when that could release something.
func TestAnUploadReadsRecordingsOnlyForHeldAudioThatFits(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	for _, step := range []struct {
		name string
		do   func()
	}{
		{"nothing held", func() { f.upload(90000, 1000) }},
		{"too few seconds left", func() { f.hold(1000); f.upload(91000, 39) }},
		{"no seconds left", func() { f.upload(92000, 0) }},
		{"funded", func() { admitClaimed(t, f.Store, "owner", 93000, 1, funded) }},
	} {
		if step.do(); *f.reads != 0 {
			t.Fatalf("%s: read %d conversations", step.name, *f.reads)
		}
	}
	f.upload(94000, 1000)
	if *f.reads != 1 {
		t.Fatalf("read %d conversations, want 1", *f.reads)
	}
	f.is("fits", map[float64]string{1000: "aside"})
	f.upload(95000, 1000)
	if *f.reads != 1 {
		t.Fatal("read again for audio already set aside")
	}
}

// The look-up never covers a retained recording, so waiting for it would hold the audio for good.
func TestRetainedAudioIsReleasedAsBefore(t *testing.T) {
	f := newHeldFixture(t)
	f.hold(1000)
	f.exec(`INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions`)
	f.upload(90000, 100)
	f.is("upload", map[float64]string{1000: "released"})
}

func TestOwnMinutesNeverTouchExpiredAudio(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 2040}))
	f.hold(1000, 2000)
	recorded := map[session.IdempotencyKey]float64{clipKey(1000): 40, clipKey(2000): 40}
	f.expire("owner") // since it was compared
	if err := pg.InTx(t.Context(), f.pool, func(tx pgx.Tx) error {
		_, out, err := releaseHeld(t.Context(), tx, recorded, "owner", false, 100.0, 0, PaidReleaseRate, "2026-12", true)
		if out.Recorded != 1 || out.Chunks != 0 {
			t.Errorf("release = %+v", out)
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
	f.upload(90000, 100)
	f.press("press", 100)
	if n := f.one(`SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND state='failed' AND NOT COALESCE(metadata ? 'already_recorded',false)`); n != 1 {
		t.Fatal("expired audio was changed")
	}
}

// A paid release without the edge's decision uses the button's statement.
func TestAPaidReleaseWithoutADecisionSkipsRepeats(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.hold(1000, 2000)
	paid := map[string]any{"subscription": map[string]any{"plan": "plus", "status": "active", "current_period_end": f.Plans.Clock.Now().AddDate(0, 1, 0).Unix()}}
	if _, err := f.docs.Raw.Doc("users/owner").Set(t.Context(), paid); err != nil {
		t.Fatal(err)
	}
	f.stall(1)
	if got, err := f.ReleasePaid(t.Context(), "owner", "paid", nil, false); !errors.Is(err, errNotCompared) {
		t.Fatalf("unread = %+v %v", got, err)
	}
	want := PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Recorded: 1, RecordedSeconds: 40}
	if got, err := f.ReleasePaid(t.Context(), "owner", "paid", nil, false); err != nil || got != want {
		t.Fatalf("release = %+v %v", got, err)
	}
	if got := f.one(`SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND metadata ? 'already_recorded'`); got != 1 {
		t.Fatal("repeat not set aside")
	}
}

// An error leaves only the conversations read before it to go by.
func TestRecordedAudioSaysHowFarItRead(t *testing.T) {
	f := newHeldFixture(t)
	f.conversation("a", recording(1000, span{1000, 1040}))
	f.conversation("b", recording(2000, span{2000, 2040}))
	for _, newest := range []bool{false, true} {
		for stall, want := range map[int]span{0: {math.Inf(-1), math.Inf(1)}, 1: {math.Inf(-1), 1000}} {
			if newest && stall == 1 {
				want = span{2000, math.Inf(1)}
			}
			if stall > 0 {
				f.stall(stall)
			}
			err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
				ctx, cancel := context.WithTimeout(t.Context(), f.compareLimit)
				defer cancel()
				_, read, err := f.Plans.recordedAudio(ctx, sc.Admitting(), []span{{0, 5000}}, newest)
				if (err != nil) != (stall > 0) || read != want {
					t.Errorf("newest %t, stall %d: read %v %v, want %v", newest, stall, read, err, want)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		}
	}
}
