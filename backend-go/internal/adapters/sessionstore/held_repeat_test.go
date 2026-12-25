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
