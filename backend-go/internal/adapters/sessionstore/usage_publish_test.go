package sessionstore

import (
	"crypto/sha256"
	"errors"
	"fmt"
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
	got, _, _, err := s.OwnerSpeech(t.Context(), uid)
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
	all, fresh, _, err := s.OwnerSpeech(t.Context(), "mixed")
	if err != nil || all[thisMonth()] != 60 || fresh[thisMonth()] != 30 {
		t.Fatalf("all %v fresh %v: %v", all, fresh, err)
	}
}

// Only what was reserved under the monthly claim is added back by the edge, and a
// chunk is counted in the month it was admitted in, even when it settles later.
func TestOnlyClaimedSpeechIsTaggedAndItKeepsItsAdmissionMonth(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"claimed": {}, "promo": {}})
	s.Plans.Clock = clock.System{}
	speech := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)}
	last := time.Now().UTC().AddDate(0, -1, 0).Format("2006-01")
	admitWithMetadata(t, s, "claimed", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 600, Period: last})
	settleNext(t, s, "claimed", speech)
	admitWithMetadata(t, s, "promo", 1000, 100, `{}`, funded)
	settleNext(t, s, "promo", speech)
	all, _, tagged, err := s.OwnerSpeech(t.Context(), "claimed")
	if err != nil || all[last] != 30 || tagged[last] != 30 || len(all) != 1 {
		t.Fatalf("claimed: all %v tagged %v: %v", all, tagged, err)
	}
	all, _, tagged, err = s.OwnerSpeech(t.Context(), "promo")
	if err != nil || all[thisMonth()] != 30 || len(tagged) != 0 {
		t.Fatalf("promo: all %v tagged %v: %v", all, tagged, err)
	}
}

// The stored decision sits in the same table as the receipts. Its allowance and
// its clock time must never be published as speech.
func TestPublishedSpeechIgnoresTheStoredDecision(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	speech := session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)}
	admitWithMetadata(t, s, "o", 1000, 100, `{}`, &session.AllowanceClaim{Seconds: 600, Period: thisMonth()})
	// Nothing has settled: the stored decision (an allowance and a clock time) is the only thing
	// in the table and none of it is speech.
	if all, fresh, tagged, err := s.OwnerSpeech(t.Context(), "o"); err != nil || len(all) != 0 || len(fresh) != 0 || len(tagged) != 0 {
		t.Fatalf("published before any speech settled: all %v fresh %v tagged %v: %v", all, fresh, tagged, err)
	}
	settleNext(t, s, "o", speech)
	// A later admission rewrites the decision rows, so they are the newest tuples in the table.
	admitWithMetadata(t, s, "o", 2000, 10, `{}`, &session.AllowanceClaim{Seconds: 600, Period: thisMonth()})
	var stored int
	if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_audio_reservations
 WHERE uid='o' AND request_key ~ '^claim(at)?:'`).Scan(&stored); err != nil || stored != 2 {
		t.Fatalf("stored decision rows = %d, %v", stored, err)
	}
	all, fresh, tagged, err := s.OwnerSpeech(t.Context(), "o")
	if err != nil || all[thisMonth()] != 30 || tagged[thisMonth()] != 30 || len(all) != 1 || len(fresh) != 0 || len(tagged) != 1 {
		t.Fatalf("published all %v fresh %v tagged %v: %v", all, fresh, tagged, err)
	}
}

// A funded owner's decision is stored as a huge stand-in, and a later engine may
// store rows this one does not know. None of them is speech.
func TestOnlyTheThreeReceiptsAreEverSpeech(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	admitWithMetadata(t, s, "o", 1000, 100, `{}`, funded)
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ('o','later:'||$1::text,$1,'none',999)`, thisMonth()); err != nil {
		t.Fatal(err)
	}
	if all, fresh, tagged, err := s.OwnerSpeech(t.Context(), "o"); err != nil || len(all)+len(fresh)+len(tagged) != 0 {
		t.Fatalf("nothing is transcribed: all %v fresh %v tagged %v: %v", all, fresh, tagged, err)
	}
	settleNext(t, s, "o", session.Result{SpeechSeconds: 50, Payload: []byte(`{"speech_seconds":1}`)})
	admitWithMetadata(t, s, "o", 9000, 100, `{}`, funded)
	if got := speechOf(t, s, "o"); got != 50 {
		t.Fatalf("speech = %v, want 50", got)
	}
}

// Seconds released by Process are reserved here and published. They are tagged
// like claimed ones, so the edge adds them back and they come off once, and
// settling gives back what they did not use.
func TestProcessedSecondsComeOffOnce(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	s.Plans.Clock = clock.System{}
	month := thisMonth()
	admitWithMetadata(t, s, "free", 1000, 6000, `{"fresh":true}`, &session.AllowanceClaim{Seconds: 0, Period: month}) // held
	setDecision(t, s, "free", 18000)
	if state, seconds := processFor(t, s, "free", "press", time.Now()); state != "processing" {
		t.Fatalf("released %q %v", state, seconds)
	}
	settleNext(t, s, "free", session.Result{SpeechSeconds: 2000, Payload: []byte(`{"speech_seconds":1}`)})
	all, fresh, tagged, err := s.OwnerSpeech(t.Context(), "free")
	if err != nil || all[month] != 2000 || tagged[month] != 2000 || len(fresh) != 0 {
		t.Fatalf("published %v, added back %v, fresh %v: %v", all, tagged, fresh, err)
	}
	// The edge signs 18000 - 2000 published + 2000 added back.
	admitWithMetadata(t, s, "free", 90000, 1, `{}`, &session.AllowanceClaim{Seconds: 18000, Period: month})
	if left, known := leftFor(t, s, "free", time.Now()); !known || left != 15999 {
		t.Fatalf("left = %v, %v; want 15999", left, known)
	}
	if state, _ := processFor(t, s, "free", "press", time.Now()); state != "processing" {
		t.Fatalf("a replayed press answers %q", state)
	}
}

// setDecision replaces the owner's stored decision with a current one.
func setDecision(t *testing.T, s *Store, uid string, seconds float64) {
	t.Helper()
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=CASE request_key WHEN $2 THEN $4::float8 ELSE $5::float8 END
 WHERE uid=$1 AND request_key IN ($2,$3)`, uid, claimKey+thisMonth(), claimAtKey+thisMonth(), seconds, float64(time.Now().Unix())); err != nil {
		t.Fatal(err)
	}
}

// Eight one-hour uploads at 30 percent speech, on the free five hours: 2.4 hours
// of speech in all. Go reserves clip length, so three are held at first; the
// seconds the others give back release them, oldest first, with no new upload.
func TestHeldAudioThatFitsIsReleasedWhenSettlingGivesSecondsBack(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	s.Plans.Clock = clock.System{}
	month := thisMonth()
	for i := range 8 {
		admitWithMetadata(t, s, "free", float64(10000*(i+1)), 3600, `{}`, &session.AllowanceClaim{Seconds: 18000, Period: month})
	}
	if got := chunkSeconds(t, s, "free", true); got != 3*3600 {
		t.Fatalf("held %v at first, want three hours", got)
	}
	speech := session.Result{SpeechSeconds: 1080, Payload: []byte(`{"speech_seconds":1}`)}
	settleNext(t, s, "free", speech) // 2520 back: one hour does not fit yet
	if got := chunkSeconds(t, s, "free", true); got != 3*3600 {
		t.Fatalf("held %v after one settled, want three hours", got)
	}
	settleNext(t, s, "free", speech) // 5040 back: the oldest hour fits
	var oldest float64
	if err := s.pool.QueryRow(t.Context(), `SELECT min(capture_start_s) FROM session_chunks WHERE uid='free' AND ready_at='infinity'`).Scan(&oldest); err != nil {
		t.Fatal(err)
	}
	if got := chunkSeconds(t, s, "free", true); got != 2*3600 || oldest != 70000 {
		t.Fatalf("held %v from %v after two settled, want two hours from 70000", got, oldest)
	}
	for range 6 {
		settleNext(t, s, "free", speech)
	}
	if held, used := chunkSeconds(t, s, "free", true), reservedSeconds(t, s, "free", "monthly:"+month); held != 0 || used != 8*1080 {
		t.Fatalf("held %v, reserved %v; want 0 and %v", held, used, 8*1080)
	}
}

// The seconds that a deleted recording reserved go back as soon as its answer closes the chunk, by whichever way it comes.
func TestADeletedRecordingGivesItsReservedSecondsBack(t *testing.T) {
	words := session.Result{Payload: []byte(`{"speech_seconds":1}`), SpeechSeconds: 100, Paid: true}
	for _, way := range []string{"record", "settle", "replay"} {
		t.Run(way, func(t *testing.T) {
			s := claimStore(t, map[string]map[string]any{"free": {}})
			s.Plans.Clock = clock.System{}
			claim := &session.AllowanceClaim{Seconds: 600, Period: thisMonth()}
			admitWithMetadata(t, s, "free", 1000, 600, `{}`, claim)
			admitWithMetadata(t, s, "free", 9000, 300, `{}`, claim)
			if held := chunkSeconds(t, s, "free", true); held != 300 {
				t.Fatalf("held %v at first, want 300", held)
			}
			leases, err := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute)
			if err != nil || len(leases) != 1 {
				t.Fatal(leases, err)
			}
			key, token := leases[0].Chunk.Key, leases[0].Reservation()
			if _, err = s.pool.Exec(t.Context(), "UPDATE session_chunks SET route='soniox',authorized_at=now() WHERE chunk_key=$1", key); err != nil {
				t.Fatal(err)
			}
			if err = s.queue.Tenant(t.Context(), "free", func(sc *queue.Scope) error {
				if way == "replay" {
					if e := s.RecordVendorReceipt(t.Context(), sc.Admitting(), key, token, words); e != nil {
						return e
					}
				}
				if _, e := s.pool.Exec(t.Context(), "UPDATE sessions SET deleted_at=now() WHERE session_id=$1", leases[0].Chunk.SessionID); e != nil {
					return e
				}
				if way == "record" {
					if e := s.RecordVendorReceipt(t.Context(), sc.Admitting(), key, token, words); !errors.Is(e, session.ErrDeleted) {
						return fmt.Errorf("record = %w", e)
					}
				}
				if way == "settle" {
					changed, e := s.Settle(t.Context(), sc.Admitting(), key, token, words)
					if changed {
						t.Error("the text of a deleted recording was settled")
					}
					return e
				}
				return nil
			}); err != nil {
				t.Fatal(err)
			}
			if way == "replay" {
				if replayed, e := s.ReplayVendorReceipt(t.Context(), session.Soniox); e != nil || !replayed {
					t.Fatal(replayed, e)
				}
			}
			if held, used := chunkSeconds(t, s, "free", true), reservedSeconds(t, s, "free", "monthly:"+thisMonth()); held != 0 || used != 300 {
				t.Fatalf("held %v, reserved %v; want 0 and 300", held, used)
			}
		})
	}
}

// Python's own use since an old decision is unknown, so settling releases
// nothing on its word; the next upload brings a fresh one and releases then.
func TestHeldAudioWaitsForACurrentDecision(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	s.Plans.Clock = clock.System{}
	claim := func(seconds int64) *session.AllowanceClaim {
		return &session.AllowanceClaim{Seconds: seconds, Period: thisMonth()}
	}
	admitWithMetadata(t, s, "free", 1000, 600, `{}`, claim(600))
	admitWithMetadata(t, s, "free", 5000, 300, `{}`, claim(600)) // held
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_audio_reservations SET seconds=seconds-3600 WHERE request_key ~ '^claimat:'`); err != nil {
		t.Fatal(err)
	}
	settleNext(t, s, "free", session.Result{SpeechSeconds: 100, Payload: []byte(`{"speech_seconds":1}`)})
	if got := chunkSeconds(t, s, "free", true); got != 300 {
		t.Fatalf("held %v on an old decision, want 300", got)
	}
	admitWithMetadata(t, s, "free", 9000, 10, `{}`, claim(400)) // Python used 200 since: 290 left after this one
	if got := chunkSeconds(t, s, "free", true); got != 300 {
		t.Fatalf("held %v with 290 left, want 300", got)
	}
	admitWithMetadata(t, s, "free", 12000, 10, `{}`, claim(600)) // 480 left after this one
	if got := chunkSeconds(t, s, "free", true); got != 0 {
		t.Fatalf("held %v with 480 left, want 0", got)
	}
}

// A failed file gives its seconds back. When the phone sends it again it takes them again, or other audio would
// use them too, and its speech, which is published as used, would never be taken off what Go has left.
func TestAFileThatSucceedsOnlyWhenSentAgainIsCharged(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	s.Plans.Clock, s.SecondTranscriber = clock.System{}, true
	month := "monthly:" + thisMonth()
	edge := &session.AllowanceClaim{Seconds: 600, Period: thisMonth()}
	admitWithMetadata(t, s, "free", 1000, 100, `{}`, edge)
	run := func(route session.Route, finish func(queue.Admitting, Lease) error) {
		t.Helper()
		leases, err := s.Claim(t.Context(), route, 1, 7200, time.Minute)
		if err != nil || len(leases) != 1 {
			t.Fatalf("claimed %d %s chunks: %v", len(leases), route, err)
		}
		if err := s.queue.Tenant(t.Context(), "free", func(sc *queue.Scope) error {
			a, l := sc.Admitting(), leases[0]
			if granted, err := s.Authorize(t.Context(), a, l.Chunk.Key, l.Reservation()); err != nil || !granted {
				t.Fatalf("authorize = %t, %v", granted, err)
			}
			return finish(a, l)
		}); err != nil {
			t.Fatal(err)
		}
	}
	run(session.GPU, func(a queue.Admitting, l Lease) error {
		_, err := s.FailGPU(t.Context(), a, l.Chunk.Key, l.Reservation(), 1, true)
		return err
	})
	admitWithMetadata(t, s, "free", 3000, 1, `{}`, edge) // gives the 100 back
	if got := reservedSeconds(t, s, "free", month); got != 1 {
		t.Fatalf("reserved %v after the failure, want 1", got)
	}
	admitWithMetadata(t, s, "free", 1000, 100, `{}`, edge) // the phone's second try
	if got := reservedSeconds(t, s, "free", month); got != 101 {
		t.Fatalf("reserved %v for the second try, want 101", got)
	}
	run(session.Modulate, func(a queue.Admitting, l Lease) error {
		_, err := s.Settle(t.Context(), a, l.Chunk.Key, l.Reservation(), session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":1}`)})
		return err
	})
	admitWithMetadata(t, s, "free", 5000, 1, `{}`, edge) // gives back what the speech did not use
	if used, got := speechOf(t, s, "free"), reservedSeconds(t, s, "free", month); used != 30 || got != 32 {
		t.Fatalf("published %v and reserved %v, want 30 and 32", used, got)
	}
}

func TestSilentGPUHandoverReleasesHeldAudio(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"free": {}})
	s.Plans.Clock = clock.System{}
	claim := &session.AllowanceClaim{Seconds: 600, Period: thisMonth()}
	admitWithMetadata(t, s, "free", 1000, 600, `{}`, claim)
	admitWithMetadata(t, s, "free", 5000, 300, `{}`, claim)
	if held := chunkSeconds(t, s, "free", true); held != 300 {
		t.Fatalf("held before handover = %v, want 300", held)
	}
	ctx := t.Context()
	leases, err := s.Claim(ctx, session.GPU, 1, 7200, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim = %v, %v", leases, err)
	}
	key, token := leases[0].Chunk.Key, leases[0].Reservation()
	if err := s.queue.Tenant(ctx, "free", func(sc *queue.Scope) error {
		a := sc.Admitting()
		if ok, err := s.Authorize(ctx, a, key, token); err != nil || !ok {
			t.Fatalf("authorize = %t, %v", ok, err)
		}
		if ok, err := s.HandoverGPU(ctx, a, key, token, DefaultMaxAttempts, true, nil); err != nil || !ok {
			t.Fatalf("handover = %t, %v", ok, err)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if held, reserved := chunkSeconds(t, s, "free", true), reservedSeconds(t, s, "free", grantKey+claim.Period); held != 0 || reserved != 300 {
		t.Fatalf("held %v, reserved %v; want 0 and 300", held, reserved)
	}
}
