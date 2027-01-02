package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// chosenFixture is an owner whose held audio is released because somebody asked: with the Process button, or
// by a payment that carries no signed decision.
type chosenFixture struct {
	coverFixture
	missed   *int
	planRead *func() // runs once, when the owner's plan was read
}

func newChosenFixture(t *testing.T) chosenFixture {
	t.Helper()
	f := chosenFixture{newCoverFixture(t), new(int), new(func())}
	f.docs = docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(string, string, string, int) {
			if do := *f.planRead; do != nil {
				*f.planRead = nil
				do()
			}
		},
		Write: func(string, string, string) {},
	})
	f.Plans.Docs = f.docs.Store
	f.observeReleaseFailed = func() { *f.missed++ }
	f.owner(map[string]any{})
	return f
}

func (f chosenFixture) owner(fields map[string]any) {
	f.t.Helper()
	if _, err := f.docs.Raw.Doc("users/owner").Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// refuse makes Firestore refuse the owner's reads.
func (f chosenFixture) refuse() { f.docs.Mark(f.t, "owner", map[string]any{}) }

func (f chosenFixture) answer() {
	f.t.Helper()
	if _, err := f.docs.Raw.Collection(docstore.MarkerCollection).Doc("owner").Delete(f.t.Context()); err != nil {
		f.t.Fatal(err)
	}
}

func (f chosenFixture) hold(starts ...float64) {
	f.t.Helper()
	for _, start := range starts {
		admitRecording(f.t, f.Store, "owner", start, 40)
	}
}

// press is the owner's Process button while the owner has left seconds.
func (f chosenFixture) press(key string, left float64) string {
	f.t.Helper()
	f.exec(`DELETE FROM session_audio_reservations WHERE request_key ~ '^claim(at)?:'`)
	storeDecision(f.t, f.Store, "owner", left, f.Plans.Clock.Now())
	var state string
	if err := f.queue.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error {
		out, err := f.ProcessHeld(f.t.Context(), sc.Admitting(), key, AudioPlan{Now: f.Plans.Clock.Now()})
		state = out.State
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
	return state
}

// is checks what became of the owner's audio held at each time. Set-aside audio keeps its copy and is not charged.
func (f chosenFixture) is(when string, want map[float64]string) {
	f.t.Helper()
	rows, err := f.pool.Query(f.t.Context(), `SELECT capture_start_s,CASE
 WHEN state='failed' AND metadata->'already_recorded'='40'::jsonb AND settled_at>=allowance_deadline AND object_uri IS NOT NULL
  AND staging_purge_at IS NULL AND NOT metadata ? 'free_period' THEN 'aside'
 WHEN state='pending' AND ready_at='infinity' AND allowance_deadline IS NOT NULL AND NOT COALESCE(metadata ? 'already_recorded',false) THEN 'held'
 WHEN state='pending' AND ready_at<'infinity' AND allowance_deadline IS NULL THEN 'released'
 ELSE state END FROM session_chunks WHERE uid='owner'`)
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

func TestTheButtonSkipsRepeatsAndSpendsTheSecondsOnTheNextFile(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.conversation("live", recording(4000, span{4000, 4040}))
	f.hold(1000, 2000, 3000, 4000)
	f.Plans.Clock = clock.Fixed{T: time.Date(2027, time.January, 1, 0, 0, 0, 0, time.UTC)}
	for range 2 { // the second is a replay of the key
		if state := f.press("press", 80); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("press", map[float64]string{1000: "held", 2000: "released", 3000: "released", 4000: "aside"}) // newest first
		if used := f.one(`SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key='monthly:2027-01'`); used != 80 {
			t.Fatalf("reserved %v", used)
		}
	}
	if state := f.press("later", 0); state != "capped" {
		t.Fatalf("no seconds left = %s", state)
	}
}

// "capped" would tell the person that their minutes are used up.
func TestTheButtonAnswersNoneWhenEverythingWasThere(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.conversation("live", recording(1000, span{1000, 2040}))
	f.hold(1000, 2000)
	if state := f.press("press", 80); state != "none" || f.one(monthlyReserved) != 0 {
		t.Fatalf("answer = %s, reserved %v", state, f.one(monthlyReserved))
	}
	f.is("press", map[float64]string{1000: "aside", 2000: "aside"})
	if n := f.transcribe(4); n != 0 {
		t.Fatalf("transcribed %d repeats", n)
	}
}

// A comparison that fails must not lose audio: what can show a repeat stays held, and the same key is judged
// afresh. A guessed time cannot show one, so that audio is released as before.
func TestTheButtonLosesNothingWhenItsComparisonFails(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.hold(1000, 2000)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"free_settled":true,"coldline_refusal":{},"allowance_held_at":"2026-12-26T00:00:00Z"}' WHERE capture_start_s=2000`)
	f.refuse()
	if state := f.press("press", 200); state != "waiting_choice" || *f.missed != 1 {
		t.Fatalf("answer = %s, missed %d", state, *f.missed)
	}
	f.is("refused", map[float64]string{1000: "held", 2000: "held"})
	const settled = `SELECT count(*) FROM session_chunks WHERE capture_start_s=2000 AND metadata ? 'free_settled'`
	if f.one(settled) != 1 {
		t.Fatal("failed comparison changed the previous settlement")
	}
	if state := f.press("empty", 0); state != "capped" { // comparing would release nothing
		t.Fatalf("no seconds left = %s", state)
	}
	f.answer()
	f.hold(3000)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}' WHERE capture_start_s=3000`)
	f.refuse()
	if state := f.press("guessed", 200); state != "processing" {
		t.Fatalf("guessed = %s", state)
	}
	f.is("guessed", map[float64]string{1000: "held", 2000: "held", 3000: "released"})
	f.answer()
	if state := f.press("press", 200); state != "processing" {
		t.Fatalf("retry = %s", state)
	}
	f.is("retry", map[float64]string{1000: "aside", 2000: "released", 3000: "released"})
	if f.one(`SELECT count(*) FROM session_chunks WHERE capture_start_s=2000 AND metadata ?| ARRAY['free_settled','coldline_refusal','allowance_held_at']`) != 0 {
		t.Fatal("new reservation kept the previous settlement or hold")
	}
}

func TestTheButtonWaitsForAMissingRecordingReader(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.hold(1000)
	docs := f.Plans.Docs
	f.Plans.Docs = nil
	if state := f.press("press", 40); state != "waiting_choice" || f.one(monthlyReserved) != 0 {
		t.Fatalf("missing reader = %s", state)
	}
	f.is("missing reader", map[float64]string{1000: "held"})
	f.Plans.Docs = docs
	if state := f.press("press", 40); state != "processing" {
		t.Fatalf("retry = %s", state)
	}
}

// A paid release without the edge's decision uses the button's statement. When the comparison fails it answers
// with an error, so that the caller asks again, and the audio stays held.
func TestAPaidReleaseWithoutADecisionSkipsRepeatsAndLosesNothing(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.conversation("live", recording(1000, span{1000, 1040}))
	f.hold(1000, 2000)
	f.owner(map[string]any{"subscription": map[string]any{"plan": "plus", "status": "active", "current_period_end": f.Plans.Clock.Now().AddDate(0, 1, 0).Unix()}})
	*f.planRead = f.refuse
	if got, err := f.ReleasePaid(t.Context(), "owner", "paid", nil, false); !errors.Is(err, errNotCompared) {
		t.Fatalf("refused = %+v %v", got, err)
	}
	f.is("refused", map[float64]string{1000: "held", 2000: "held"})
	f.answer()
	want := PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Recorded: 1, RecordedSeconds: 40}
	for _, dryRun := range []bool{true, false} {
		if got, err := f.ReleasePaid(t.Context(), "owner", "paid", nil, dryRun); err != nil || got != want {
			t.Fatalf("dry run %t = %+v %v", dryRun, got, err)
		}
	}
	f.is("paid", map[float64]string{1000: "aside", 2000: "released"})
	if n := f.transcribe(4); n != 1 {
		t.Fatalf("transcribed %d files, want only the new one", n)
	}
	if used := f.one(monthlyReserved); used != 0 {
		t.Fatalf("reserved %v on a paid release", used)
	}
	if got, err := f.ReleasePaid(t.Context(), "owner", "paid", nil, false); err != nil || got != (PaidRelease{State: "processing"}) {
		t.Fatalf("replay = %+v %v", got, err)
	}
}

// More audio than one call compares: what was not compared stays held, and each call gets further.
func TestAudioPastTheLimitOfOneComparisonStaysHeld(t *testing.T) {
	const day, n = 86400.0, recordedWindows + 2
	first, second, last := day, 2*day, n*day
	crowded := func(t *testing.T) chosenFixture {
		t.Helper()
		f := newChosenFixture(t)
		for i := range n {
			f.hold(float64(i+1) * day)
		}
		f.conversation("last", recording(last, span{last, last + 40}))
		return f
	}
	t.Run("button, newest first", func(t *testing.T) {
		f := crowded(t)
		for _, step := range []struct {
			left float64
			want map[float64]string
		}{
			{40, map[float64]string{first: "held", last - 2*day: "held", last - day: "released", last: "aside"}},
			{40 * n, map[float64]string{first: "released", second: "released"}},
		} {
			if state := f.press("press", step.left); state != "processing" {
				t.Fatalf("answer = %s", state)
			}
			f.is("press", step.want)
			f.exec(`DELETE FROM session_audio_reservations WHERE request_key !~ '^claim'`)
		}
	})
	t.Run("paid, oldest first", func(t *testing.T) {
		f := crowded(t)
		f.owner(map[string]any{"subscription": map[string]any{"plan": "plus", "status": "active", "current_period_end": f.Plans.Clock.Now().AddDate(0, 1, 0).Unix()}})
		if got, err := f.ReleasePaid(t.Context(), "owner", "one", nil, false); err != nil || got.Chunks != recordedWindows || got.OverLimit != 2 {
			t.Fatalf("release = %+v %v", got, err)
		}
		f.is("first call", map[float64]string{first: "released", last - day: "held", last: "held"})
		if got, err := f.ReleasePaid(t.Context(), "owner", "two", nil, false); err != nil || got.Chunks != 1 || got.Recorded != 1 || got.OverLimit != 0 {
			t.Fatalf("release = %+v %v", got, err)
		}
	})
}

// The newest audio always gets an answer from the button, however many recordings are around it.
func TestACrowdedHalfDayDoesNotBlockTheButton(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.crowd(200000, recordedReads+5)
	f.hold(202000, 900000)
	for i, want := range []map[float64]string{{202000: "held", 900000: "released"}, {202000: "released"}} {
		if state := f.press(string(rune('a'+i)), 40); state != "processing" {
			t.Fatalf("answer = %s", state)
		}
		f.is("press", want)
		f.exec(`DELETE FROM session_audio_reservations WHERE request_key LIKE 'monthly:%'`)
	}
}

// The lookup never covers a retained recording, so waiting for it would hold the audio for good.
func TestTheButtonReleasesRetainedAudioAsBefore(t *testing.T) {
	t.Parallel()
	f := newChosenFixture(t)
	f.hold(1000)
	f.exec(`INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions`)
	if state := f.press("press", 100); state != "processing" {
		t.Fatalf("answer = %s", state)
	}
	f.is("press", map[float64]string{1000: "released"})
}
