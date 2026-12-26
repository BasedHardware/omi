package sessionstore

import (
	"crypto/sha256"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	iPhoneClip   = `{"client_device_id":"` + iPhone + `"}`
	repeatsAside = `SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND state='failed' AND metadata->'already_recorded'='40'::jsonb`
	othersFreed  = `SELECT count(*) FROM session_chunks WHERE capture_start_s=2000 AND state='pending' AND allowance_deadline IS NULL AND ready_at<'infinity'`
)

// heldRepeat is an owner whose used-up month holds two files: a live recording has the audio of the one at 1000 s.
func heldRepeat(t *testing.T) coverFixture {
	t.Helper()
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	f.conversation("live", recording(900, span{900, 1100}))
	for start, seconds := range map[float64]float64{1000: 40, 2000: 30} {
		admitWithMetadata(t, f.Store, "owner", start, seconds, iPhoneClip, &session.AllowanceClaim{Period: thisMonth()})
	}
	if held := chunkSeconds(t, f.Store, "owner", true); held != 70 {
		t.Fatalf("held %v, want 70", held)
	}
	return f
}

// A later upload with minutes left gives them to the held audio, but not to audio a conversation already has:
// its words would be written, and charged, a second time.
func TestAnUploadDoesNotChargeHeldAudioThatAConversationHas(t *testing.T) {
	f := heldRepeat(t)
	admitWithMetadata(t, f.Store, "owner", 9000, 10, iPhoneClip, &session.AllowanceClaim{Seconds: 60, Period: thisMonth()})
	if aside, freed, reserved := f.one(repeatsAside), f.one(othersFreed), f.one(monthlyReserved); aside != 1 || freed != 1 || reserved != 40 {
		t.Fatalf("%v repeats set aside, %v others released, %v reserved; want 1, 1 and 40", aside, freed, reserved)
	}
}

func TestASettlementDoesNotChargeHeldAudioThatAConversationHas(t *testing.T) {
	f := heldRepeat(t)
	admitWithMetadata(t, f.Store, "owner", 9000, 60, iPhoneClip, &session.AllowanceClaim{Seconds: 60, Period: thisMonth()})
	if held := chunkSeconds(t, f.Store, "owner", true); held != 70 {
		t.Fatalf("held %v before settling, want 70", held)
	}
	settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 5, Payload: []byte(`{"speech_seconds":1}`)})
	if aside, freed, reserved := f.one(repeatsAside), f.one(othersFreed), f.one(monthlyReserved); aside != 1 || freed != 1 || reserved != 35 {
		t.Fatalf("%v repeats set aside, %v others released, %v reserved; want 1, 1 and 35", aside, freed, reserved)
	}
}

// A repeat costs nothing, so one that is longer than the seconds left must not keep other audio waiting.
func TestALongRepeatDoesNotKeepOtherHeldAudioWaiting(t *testing.T) {
	f := heldRepeat(t)
	admitWithMetadata(t, f.Store, "owner", 9000, 10, iPhoneClip, &session.AllowanceClaim{Seconds: 40, Period: thisMonth()})
	if aside, freed, reserved := f.one(repeatsAside), f.one(othersFreed), f.one(monthlyReserved); aside != 1 || freed != 1 || reserved != 40 {
		t.Fatalf("%v repeats set aside, %v others released, %v reserved; want 1, 1 and 40", aside, freed, reserved)
	}
}

// A hold that ran out waits only for a worker to close it. It is not released, and is not in the way of the next.
func TestAnExpiredHoldDoesNotKeepOtherHeldAudioWaiting(t *testing.T) {
	f := newCoverFixture(t)
	f.Plans.Clock = clock.System{}
	for start, seconds := range map[float64]float64{1000: 40, 2000: 30} {
		admitWithMetadata(t, f.Store, "owner", start, seconds, iPhoneClip, &session.AllowanceClaim{Period: thisMonth()})
	}
	f.exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 minute' WHERE capture_start_s=1000`)
	admitWithMetadata(t, f.Store, "owner", 9000, 10, iPhoneClip, &session.AllowanceClaim{Seconds: 40, Period: thisMonth()})
	const closing = `SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND state='pending' AND allowance_deadline<=statement_timestamp()`
	if left, freed, reserved := f.one(closing), f.one(othersFreed), f.one(monthlyReserved); left != 1 || freed != 1 || reserved != 40 {
		t.Fatalf("%v expired left alone, %v others released, %v reserved; want 1, 1 and 40", left, freed, reserved)
	}
}

// An upload signed just before midnight at the end of a month is charged to that month, and so is what it releases.
func TestHeldAudioIsReleasedInTheMonthOfTheDecision(t *testing.T) {
	const december = `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key='monthly:2026-12'`
	before, after := time.Date(2026, 12, 31, 23, 58, 0, 0, time.UTC), time.Date(2027, 1, 1, 0, 1, 0, 0, time.UTC)
	for name, settled := range map[string]bool{"an upload after midnight": false, "a settlement after midnight": true} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			f.Plans.Clock = clock.Fixed{T: before}
			admitWithMetadata(t, f.Store, "owner", 2000, 30, iPhoneClip, &session.AllowanceClaim{Period: "2026-12"})
			reserved := 40.0
			if settled {
				admitWithMetadata(t, f.Store, "owner", 9000, 60, iPhoneClip, &session.AllowanceClaim{Seconds: 60, Period: "2026-12"})
				f.Plans.Clock = clock.Fixed{T: after}
				settleNext(t, f.Store, "owner", session.Result{SpeechSeconds: 5, Payload: []byte(`{"speech_seconds":1}`)})
				reserved = 35
			} else {
				f.Plans.Clock = clock.Fixed{T: after}
				admitWithMetadata(t, f.Store, "owner", 9000, 10, iPhoneClip, &session.AllowanceClaim{Seconds: 60, Period: "2026-12"})
			}
			if freed, got, all := f.one(othersFreed), f.one(december), f.one(monthlyReserved); freed != 1 || got != reserved || all != reserved {
				t.Fatalf("%v released, %v reserved in December and %v in all; want 1, %v and %v", freed, got, all, reserved, reserved)
			}
		})
	}
}

// A lookup that fails must neither fail the upload nor charge audio that nobody compared.
func TestHeldAudioStaysHeldWhileItsRecordingsCannotBeRead(t *testing.T) {
	f := heldRepeat(t)
	f.docs.Mark(t, "owner", map[string]any{}) // Firestore refuses the owner's reads
	failed := 0
	f.observeReleaseFailed = func() { failed++ }
	key := session.Key("owner", 9000, sha256.Sum256([]byte("clip")))
	if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		_, inserted, err := f.AdmitUpload(t.Context(), sc.Admitting(), key.UploadID(), []session.Chunk{{
			UID: "owner", Key: key, CaptureStart: 9000, CaptureEnd: 9010, Metadata: []byte(iPhoneClip),
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
		}}, session.UploadDetails{Files: 1, Lane: "fresh", Plan: &session.PlanObservation{Plan: "basic", Now: time.Now()},
			Allowance: &session.AllowanceClaim{Seconds: 60, Period: thisMonth()}})
		if !inserted {
			t.Fatal("the upload was not admitted")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
	if held, reserved := chunkSeconds(t, f.Store, "owner", true), f.one(monthlyReserved); held != 70 || reserved != 10 || failed != 1 {
		t.Fatalf("held %v, reserved %v, %d failures; want 70, 10 and 1", held, reserved, failed)
	}
}

// Only what nobody asked for shares the owner's one lookup a minute. A paid release goes on, also with no expired audio.
func TestAPaidReleaseDoesNotWaitForTheLookupOfTheMinute(t *testing.T) {
	f := heldRepeat(t)
	if err := f.takeRecordingRead(t.Context(), "owner"); err != nil {
		t.Fatal(err)
	}
	if got := f.release("paid", fullCover, false); got.Chunks != 1 || got.Recorded != 1 {
		t.Fatalf("released = %+v", got)
	}
}
