package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionPublicationAndSummaryOnPostgresAndFirestore(t *testing.T) {
	ctx := t.Context()
	h := queuetest.Open(t, queuetest.Policy())
	pool, setupErr := pgxpool.New(ctx, h.URL)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	t.Cleanup(pool.Close)
	q := h.Store
	s := sessionstore.New(pool, q)
	if err := s.Migrate(ctx, sessionstore.HiddenSpeechFile); err != nil {
		t.Fatal(err)
	}
	privacy := sessionprivacy.New(pool)
	if err := privacy.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	db := docstoretest.Open(t)
	uid := "session-integration"
	owner := db.Raw.Collection("users").Doc(uid)
	if _, err := owner.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	ops := map[string]int{}
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	count := func(path, op string, n int) { ops[path+"/"+op] += n }
	writer := batchconv.SessionWriter{Docs: db.Store, Codec: codec, Clock: clock.Fixed{T: now}, Count: count}
	outbox := batchfollow.SessionOutbox{Docs: db.Store, Count: count}
	scope := func(fn func(queue.Admitting) error) {
		t.Helper()
		if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error { return fn(sc.Admitting()) }); err != nil {
			t.Fatal(err)
		}
	}
	var chunks []session.Chunk
	admit := func(capture float64, metadata []byte) {
		t.Helper()
		scope(func(a queue.Admitting) error {
			key := session.Key(uid, capture, sha256.Sum256([]byte{byte(capture)}))
			row, _, err := s.Admit(ctx, a, session.Chunk{UID: uid, Key: key, State: session.Pending, Route: session.GPU,
				CaptureStart: capture, CaptureEnd: capture + 1, Metadata: metadata,
				Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}})
			if err != nil {
				return err
			}
			chunks = append(chunks, row)
			return nil
		})
	}
	admit(100, nil)
	scope(func(a queue.Admitting) error {
		return s.Publish(ctx, a, chunks[0].SessionID, now, writer)
	})
	sid := chunks[0].SessionID
	doc := owner.Collection("conversations").Doc(sid)
	placeholder, setupErr := doc.Get(ctx)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	if fields := placeholder.Data(); fields["sync_recorded_end_at"] != time.Unix(101, 0).UTC() || fields["capture_time_trust"] != nil {
		t.Fatalf("placeholder clock: close=%v trust=%v", fields["sync_recorded_end_at"], fields["capture_time_trust"])
	}
	admit(101, nil)
	if chunks[1].SessionID != sid {
		t.Fatalf("late chunk joined %q, want %q", chunks[1].SessionID, sid)
	}
	admit(102, []byte(`{"untrusted_capture":true,"recovery_id":"file-a"}`))
	if chunks[2].SessionID == sid {
		t.Fatal("guessed capture joined a trusted session")
	}
	scope(func(a queue.Admitting) error {
		return s.Publish(ctx, a, chunks[2].SessionID, now, writer)
	})
	guessed, setupErr := owner.Collection("conversations").Doc(chunks[2].SessionID).Get(ctx)
	if setupErr != nil || guessed.Data()["capture_time_trust"] != "untrusted" {
		t.Fatalf("missing untrusted placeholder: %v", setupErr)
	}
	var wakes []string
	s.ReceiptCandidates = func(_ context.Context, owner string, ids []string) {
		if owner != uid {
			t.Fatal("wrong publication owner")
		}
		wakes = append(wakes, ids...)
	}
	leases, setupErr := s.Claim(ctx, session.GPU, 3, 3, time.Minute)
	if setupErr != nil || len(leases) != 2 || leases[0].Chunk.CaptureStart != 100 || leases[1].Chunk.CaptureStart != 101 {
		t.Fatalf("lease order: %+v %v", leases, setupErr)
	}
	recovered, setupErr := s.Claim(ctx, session.GPU, 1, 1, time.Minute)
	if setupErr != nil || len(recovered) != 1 || recovered[0].Chunk.SessionID != chunks[2].SessionID {
		t.Fatalf("expected separate claim for guessed capture: %v", setupErr)
	}
	scope(func(a queue.Admitting) error {
		finish := func(held sessionstore.Lease, text string) error {
			granted, err := s.Authorize(ctx, a, held.Chunk.Key, held.Reservation())
			if err != nil || !granted {
				t.Fatalf("grant: %v %v", granted, err)
			}
			raw, err := json.Marshal(map[string]any{
				"audio_seconds": 1, "speech_seconds": .5,
				"words":       []map[string]any{{"word": text, "timestamp": []float64{.25, .75}}},
				"diarization": map[string]any{"turns": []map[string]any{{"start": .25, "end": .75, "speaker": "SPEAKER_00"}}},
			})
			if err != nil {
				return err
			}
			changed, err := s.Settle(ctx, a, held.Chunk.Key, held.Reservation(), session.Result{Payload: raw, SpeechSeconds: .5, Paid: true})
			if err == nil && !changed {
				t.Fatal("settlement was lost")
			}
			return err
		}
		if err := finish(recovered[0], "recovered"); err != nil {
			return err
		}
		if err := finish(leases[1], "late"); err != nil {
			return err
		}
		if err := s.Summarize(ctx, a, sessionstore.SummaryTarget{UID: uid, ID: sid, Revision: 1}, now.Add(20*time.Minute), outbox); err != nil {
			return err
		}
		if ops["summary/write"] != 0 {
			t.Fatal("summary ran with an unsettled chunk")
		}
		if err := finish(leases[0], "early"); err != nil {
			return err
		}
		if err := s.Publish(ctx, a, sid, now, writer); err != nil {
			return err
		}
		if ops["flush/write"] != 0 || len(wakes) != 0 {
			t.Fatal("session flushed before debounce")
		}
		return s.Publish(ctx, a, sid, now.Add(time.Minute), writer)
	})
	if len(wakes) != 2 || !slices.Contains(wakes, chunks[0].Key.UploadID()) || !slices.Contains(wakes, chunks[1].Key.UploadID()) {
		t.Fatalf("missing post-flush receipt candidates: %v", wakes)
	}
	snapshot, setupErr := doc.Get(ctx)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	stored := snapshot.Data()
	closeAt := time.Unix(102, 0).UTC()
	if stored["finished_at"] != closeAt || stored["sync_recorded_end_at"] != closeAt || stored["capture_time_trust"] != nil {
		t.Fatalf("published clock: finish=%v close=%v trust=%v", stored["finished_at"], stored["sync_recorded_end_at"], stored["capture_time_trust"])
	}
	raw, setupErr := json.Marshal(map[string]any{"base64": stored["transcript_segments"]})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	segments, setupErr := codec.Decode(uid, crypt.Transcript{Segments: raw, Compressed: true})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	var transcript []struct {
		Text  string  `json:"text"`
		Start float64 `json:"start"`
	}
	encoded, setupErr := json.Marshal(segments)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	if err := json.Unmarshal(encoded, &transcript); err != nil {
		t.Fatal(err)
	}
	if len(transcript) != 2 || !slices.Equal([]string{transcript[0].Text, transcript[1].Text}, []string{"Early", "Late"}) ||
		transcript[0].Start != .25 || transcript[1].Start != 1.25 {
		t.Fatalf("capture order or offsets: %+v", transcript)
	}
	scope(func(a queue.Admitting) error {
		if err := s.Summarize(ctx, a, sessionstore.SummaryTarget{UID: uid, ID: sid, Revision: 2}, now.Add(9*time.Minute), outbox); err != nil {
			return err
		}
		if ops["summary/write"] != 0 {
			t.Fatal("summary ran before ten minutes")
		}
		for range 2 {
			if err := s.Summarize(ctx, a, sessionstore.SummaryTarget{UID: uid, ID: sid, Revision: 2}, now.Add(11*time.Minute), outbox); err != nil {
				return err
			}
		}
		return nil
	})
	if ops["summary/write"] != 1 || ops["summary/read"] != 3 {
		t.Fatalf("summary outbox operation count: %v", ops)
	}
	t.Logf("session operations for two results, including summary: %v", ops)
	if _, err := doc.Delete(ctx); err != nil {
		t.Fatal(err)
	}
	scope(func(a queue.Admitting) error {
		row := chunks[0]
		row.CaptureStart, row.CaptureEnd = 103, 104
		row.Key = session.Key(uid, 103, sha256.Sum256([]byte("three")))
		var setupErr error
		if row, _, setupErr = s.Admit(ctx, a, row); setupErr != nil {
			return setupErr
		}
		claims, setupErr := s.Claim(ctx, session.GPU, 2, 2, time.Minute)
		if setupErr != nil || len(claims) != 1 {
			t.Fatalf("late lease: %+v %v", claims, setupErr)
		}
		if granted, err := s.Authorize(ctx, a, row.Key, claims[0].Reservation()); err != nil || !granted {
			t.Fatalf("late grant: %v %v", granted, err)
		}
		raw := []byte(`{"audio_seconds":1,"speech_seconds":0.5,"words":[{"word":"three","timestamp":[0,0.5]}]}`)
		if _, err := s.Settle(ctx, a, row.Key, claims[0].Reservation(), session.Result{Payload: raw, SpeechSeconds: .5}); err != nil {
			return err
		}
		if err := s.Publish(ctx, a, sid, now.Add(time.Minute), writer); err != nil {
			return err
		}
		row.CaptureStart, row.CaptureEnd = 104, 105
		row.Key = session.Key(uid, 104, sha256.Sum256([]byte("four")))
		_, _, setupErr = s.Admit(ctx, a, row)
		if !errors.Is(setupErr, session.ErrDeleted) {
			t.Fatalf("late upload recreated deleted session: %v", setupErr)
		}
		return nil
	})
	if db.Exists(t, "users/"+uid+"/conversations/"+sid) {
		t.Fatal("conversation was recreated")
	}

	// A free owner's parked chunk opens no processing placeholder until it is released.
	free := "session-free-plan"
	if _, err := db.Raw.Collection("users").Doc(free).Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	s.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	freeScope := func(fn func(queue.Admitting) error) {
		t.Helper()
		if err := q.Tenant(ctx, free, func(sc *queue.Scope) error { return fn(sc.Admitting()) }); err != nil {
			t.Fatal(err)
		}
	}
	var held session.Chunk
	freeScope(func(a queue.Admitting) error {
		var err error
		held, _, err = s.Admit(ctx, a, session.Chunk{UID: free, Key: session.Key(free, 200, sha256.Sum256([]byte("held"))),
			State: session.Pending, Route: session.Soniox, CaptureStart: 200, CaptureEnd: 201,
			Object: session.ObjectRef{URI: "gs://fixture/held", Generation: 7}})
		return err
	})
	// Mirror the workerd loop: publish only what discovery offers.
	publishDiscovered := func() {
		t.Helper()
		page, _, err := privacy.PublicationPage(ctx, time.Now(), sessionprivacy.PublicationCursor{})
		if err != nil {
			t.Fatal(err)
		}
		for _, row := range page {
			if row.UID == free {
				freeScope(func(a queue.Admitting) error { return s.Publish(ctx, a, row.ID, now, writer) })
			}
		}
	}
	heldDoc := "users/" + free + "/conversations/" + held.SessionID
	publishDiscovered()
	if db.Exists(t, heldDoc) {
		t.Fatal("parked chunk opened a processing placeholder")
	}
	freeScope(func(a queue.Admitting) error {
		backlog, err := s.ProcessHeld(ctx, a, "release", sessionstore.AudioPlan{Plan: "basic", NewFree: true, Now: now})
		if err == nil && backlog.State != "processing" {
			t.Fatalf("release state = %q", backlog.State)
		}
		return err
	})
	publishDiscovered()
	released, releaseErr := db.Raw.Doc(heldDoc).Get(ctx)
	if releaseErr != nil || released.Data()["status"] != "processing" {
		t.Fatalf("released chunk placeholder: %v %v", releaseErr, released.Data())
	}
}

// Exercise both migrations together at the adapter composition boundary.
func TestFinishedRecordingPublicationTargets(t *testing.T) {
	store, _, pool, _ := openSessionHTTPTestStores(t)
	ctx := t.Context()
	if err := store.Ready(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,kind,dirty_since,last_result_at,finish)
 SELECT 'owner',id,id,1,2,2,1,'native_record',now(),now(),CASE WHEN id='finished' THEN '{}'::jsonb END
 FROM (VALUES ('finished'),('open')) AS recordings(id)`); err != nil {
		t.Fatal(err)
	}
	targets, err := store.PublicationTargets(ctx, time.Now(), 10)
	if err != nil || len(targets) != 1 || targets[0].ID != "finished" {
		t.Fatalf("only the finished recording skips the debounce: %+v %v", targets, err)
	}
}
