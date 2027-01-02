package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Every test states the wanted rule: undecided speech stays due, reserved and unpublished.
func (f coverFixture) wantDeferred() {
	const due, reserved = 1.0, 30.0
	f.t.Helper()
	if s, d, r := speechOf(f.t, f.Store, "owner"), f.one(dueCount), f.one(monthlyReserved); s != 0 || d != due || r != reserved {
		f.t.Errorf("published %v, due %v, reserved %v; want 0, %v, %v", s, d, r, due, reserved)
	}
}

const age24 = `UPDATE session_chunks SET settled_at=statement_timestamp()-interval '25 hours' WHERE metadata ? 'speech_due'`

// L1: the first check ever made happens after a day and one Firestore read fails.
func TestDueScanFirstReadFailsAfterADay(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(age24)
	f.docs.Mark(t, "owner", map[string]any{})
	f.wantDeferred()
}

func (f coverFixture) phoneFiles(n int, first float64) {
	f.t.Helper()
	f.Plans.Clock = clock.System{}
	for i := range n {
		admitWithMetadata(f.t, f.Store, "owner", first+float64(i)*86400, 40, freshPhone, &session.AllowanceClaim{Period: thisMonth(), Seconds: 1 << 30})
		settleNext(f.t, f.Store, "owner", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)})
	}
}

// D1: a recording of the same phone and seconds exists but cannot answer yet.
func TestDueScanWaitsForAnInconclusiveRecording(t *testing.T) {
	same := recording(900, span{900, 1100})
	for name, c := range map[string]map[string]any{
		"units not landed": with(same, "record_units_landed_seal_at", nil),
		"reopened":         with(same, "record_audio_closed", false),
		"upload open":      with(same, "record_upload_sessions", map[string]any{"s": 1}),
		"partial":          with(same, "record_audio_partial", true),
		"merged":           with(same, "smart_merge", map[string]any{"role": "survivor"}),
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.conversation("live", c)
			settlePhone(t, f, freshPhone)
			f.exec(twoHours)
			f.wantDeferred()
		})
	}
}

func TestDueScanPackedRecording(t *testing.T) {
	f := newCoverFixture(t)
	settlePhone(t, f, freshPhone)
	f.exec(age24)
	store := func(packed string) {
		file := map[string]any{"chunk_timestamps": []any{900.0}, "chunk_spans": packed}
		f.conversation("live", with(recording(900), "audio_files", []any{file}))
	}
	store("z1:bad")
	f.wantDeferred()

	// The repaired span [900, 1100] covers the whole upload [1000, 1040].
	store("z1:eJxz6FFgAAGHiQZgGgAVGwHu")
	f.exec(nextMinute)
	if s, d, r := speechOf(t, f.Store, "owner"), f.one(dueCount), f.one(monthlyReserved); s != 0 || d != 0 || r != 0 {
		t.Errorf("repeat published %v, due %v, reserved %v; want all zero", s, d, r)
	}
}

// D2: the matching recording began more than twelve hours before the file.
func TestDueScanFindsOvernightRecording(t *testing.T) {
	f := newCoverFixture(t)
	f.conversation("live", recording(50000-13*3600, span{49000, 51000}))
	f.phoneFiles(1, 50000)
	f.exec(twoHours)
	if s := speechOf(t, f.Store, "owner"); s != 0 {
		t.Errorf("a full repeat was debited %v seconds", s)
	}
}

// S1: CloseCopyGone marks the row settled; a covered release then reserves it again.
func TestDueScanReplacedCopySettlesItsNewReservation(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.release("first", session.AllowanceClaim{Seconds: 100}, false)
	claims, err := f.Claim(t.Context(), session.GPU, 1, 7200, time.Minute)
	if err != nil || len(claims) != 1 {
		t.Fatalf("claim %v %v", claims, err)
	}
	if err = f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		if closed, e := f.CloseCopyGone(t.Context(), sc.Admitting(), claims[0]); e != nil || !closed {
			t.Fatalf("close %v %v", closed, e)
		}
		c := claims[0].Chunk // the phone's new copy lands, its admission does not
		return f.Replaced(t.Context(), sc.Admitting(), c.Key, c.Object, session.ObjectRef{URI: c.Object.URI, Generation: time.Now().UnixMicro()})
	}); err != nil {
		t.Fatal(err)
	}
	if got := f.release("cover", session.AllowanceClaim{Seconds: 100}, false); got.Chunks != 1 {
		t.Fatalf("release %+v", got)
	}
	f.transcribe(5)

	f.release("again", session.AllowanceClaim{Seconds: 100}, false) // runs settleReservedSQL
	if r := f.one(monthlyReserved); r != 5 {
		t.Errorf("5 seconds were used but %v stay reserved", r)
	}
}

// An unproven recording that is later proven ends in exactly one outcome.
func TestDueScanResolvesWhenRecordingAnswers(t *testing.T) {
	for want, final := range map[float64]map[string]any{0: recording(900, span{900, 1100}), 30: recording(900, span{900, 950})} {
		f := newCoverFixture(t)
		f.conversation("live", with(final, "record_units_landed_seal_at", nil))
		settlePhone(t, f, freshPhone)
		f.exec(age24)
		f.wantDeferred()
		f.conversation("live", final)
		f.exec(nextMinute)
		for range 2 {
			if s, d, r := speechOf(t, f.Store, "owner"), f.one(dueCount), f.one(monthlyReserved); s != want || d != 0 || r != want {
				t.Errorf("published %v, due %v, reserved %v; want %v, 0, %v", s, d, r, want, want)
			}
		}
	}
}
