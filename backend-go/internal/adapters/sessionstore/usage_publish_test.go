package sessionstore

import (
	"crypto/sha256"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func thisMonth() string { return time.Now().UTC().Format("2006-01") }

// settleNext claims, authorizes and settles the next chunk with the given result.
func settleNext(t *testing.T, s *Store, uid string, result session.Result) {
	t.Helper()
	claims, err := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute)
	if err != nil || len(claims) != 1 {
		t.Fatalf("claim = %v, %v", claims, err)
	}
	err = s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		if granted, authErr := s.Authorize(t.Context(), a, claims[0].Chunk.Key, claims[0].Reservation()); authErr != nil || !granted {
			t.Fatalf("authorize = %t, %v", granted, authErr)
		}
		if changed, settleErr := s.Settle(t.Context(), a, claims[0].Chunk.Key, claims[0].Reservation(), result); settleErr != nil || !changed {
			t.Fatalf("settle = %t, %v", changed, settleErr)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func admitWithMetadata(t *testing.T, s *Store, uid string, start, duration float64, metadata string, claim *session.AllowanceClaim) {
	t.Helper()
	err := s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
		_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), key.UploadID(), []session.Chunk{{
			UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + duration, Metadata: []byte(metadata),
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
		}}, session.UploadDetails{Files: 1, Lane: "fresh", Allowance: claim})
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}

func speechOf(t *testing.T, s *Store, uid string) float64 {
	t.Helper()
	got, _, err := s.OwnerSpeech(t.Context(), uid)
	if err != nil {
		t.Fatal(err)
	}
	return got[thisMonth()]
}

func TestOnlyOrdinarySettledSpeechIsRecordedForPublishing(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"ordinary": {}, "journal": {}, "byok": {}, "failed": {}})
	speech := session.Result{SpeechSeconds: 30, Paid: true, Payload: []byte(`{"speech_seconds":1}`)}
	for i, tc := range []struct {
		uid, metadata string
		result        session.Result
		want          float64
	}{
		{"ordinary", `{}`, speech, 30},
		{"journal", `{"journal_content":"c"}`, speech, 0},
		{"byok", `{"funding":"byok"}`, speech, 0},
		{"failed", `{}`, session.Result{Failed: true}, 0},
	} {
		admitWithMetadata(t, s, tc.uid, float64(1000*(i+1)), 100, tc.metadata, funded)
		settleNext(t, s, tc.uid, tc.result)
		if got := speechOf(t, s, tc.uid); got != tc.want {
			t.Errorf("%s recorded %v, want %v", tc.uid, got, tc.want)
		}
	}
	// Another settlement adds to the same month's receipt: it only grows.
	admitWithMetadata(t, s, "ordinary", 9000, 100, `{}`, funded)
	settleNext(t, s, "ordinary", speech)
	if got := speechOf(t, s, "ordinary"); got != 60 {
		t.Fatalf("receipt = %v, want 60", got)
	}
}

// Go reserves clip length; the ledger counts speech. A settled chunk keeps only its
// speech seconds and a failed one nothing, whichever path settled it.
func TestSettlingGivesBackWhatTheChunkDidNotUse(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	month := "monthly:" + thisMonth()
	edge := &session.AllowanceClaim{Seconds: 600, Period: thisMonth()}
	s.Plans.Clock = clock.System{}
	admitWithMetadata(t, s, "free", 1000, 100, `{}`, edge)
	admitWithMetadata(t, s, "free", 2000, 100, `{}`, edge)
	if got := reservedSeconds(t, s, "free", month); got != 200 {
		t.Fatalf("reserved = %v, want 200", got)
	}
	settleNext(t, s, "free", session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)})
	settleNext(t, s, "free", session.Result{Failed: true})
	// The next admission settles the books first: 100 -> 30 and 100 -> 0.
	admitWithMetadata(t, s, "free", 3000, 1, `{}`, edge)
	if got := reservedSeconds(t, s, "free", month); got != 31 {
		t.Fatalf("reserved after settling = %v, want 31", got)
	}
	// A repeat gives nothing back twice.
	admitWithMetadata(t, s, "free", 4000, 1, `{}`, edge)
	if got := reservedSeconds(t, s, "free", month); got != 32 {
		t.Fatalf("reserved after repeat = %v, want 32", got)
	}
}

func TestFreshLaneSpeechIsRecordedApartAndNeverAddsToReservationSums(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"mixed": {}})
	speech := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)}
	admitWithMetadata(t, s, "mixed", 1000, 100, `{"fresh":true}`, funded)
	settleNext(t, s, "mixed", speech)
	admitWithMetadata(t, s, "mixed", 2000, 100, `{}`, funded)
	settleNext(t, s, "mixed", speech)
	all, fresh, err := s.OwnerSpeech(t.Context(), "mixed")
	if err != nil || all[thisMonth()] != 60 || fresh[thisMonth()] != 30 {
		t.Fatalf("all %v fresh %v: %v", all, fresh, err)
	}
}
