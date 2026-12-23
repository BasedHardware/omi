package main

import (
	"crypto/sha256"
	"encoding/json"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type markedWord struct {
	text       string
	start, end float64
}

type markedUpload struct {
	offset, seconds float64
	words           []markedWord
}

// publishMarked admits, settles and publishes uploads naming a conversation that
// already holds live text and an earlier Python sync upload, then returns every
// word the owner has, across all conversations, in transcript order.
func publishMarked(t *testing.T, stored []map[string]any, uploads ...markedUpload) []string {
	t.Helper()
	const uid, origin = "marked-owner", 1_000_000.0
	ctx := t.Context()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	store := sessionstore.New(pool, h.Store)
	if err = store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err = sessionprivacy.New(pool).Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	db := docstoretest.Open(t)
	owner := db.Raw.Collection("users").Doc(uid)
	if _, err = owner.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
		t.Fatal(err)
	}
	segments := make([]any, len(stored))
	for i, segment := range stored {
		segments[i] = segment
	}
	at := time.Unix(origin, 0).UTC()
	if _, err = owner.Collection("conversations").Doc("marked").Set(ctx, map[string]any{
		"id": "marked", "status": "completed", "data_protection_level": "standard", "record_lane_owner": "batch_sync_v1",
		"source": "omi", "client_device_id": "ios_01234567", "started_at": at, "created_at": at,
		"finished_at": at.Add(30 * time.Second), "sync_content_revision": int64(1), "has_content": true,
		"transcript_segments": segments,
	}); err != nil {
		t.Fatal(err)
	}
	codec := crypt.New("0123456789abcdef0123456789abcdef")
	now := time.Now()
	writer := batchconv.SessionWriter{Docs: db.Store, Codec: codec, Clock: clock.Fixed{T: now}, Count: func(string, string, int) {}}
	for _, upload := range uploads {
		words := make([]map[string]any, len(upload.words))
		for i, word := range upload.words {
			words[i] = map[string]any{"word": word.text, "timestamp": []float64{word.start, word.end}}
		}
		raw, marshalErr := json.Marshal(map[string]any{"audio_seconds": upload.seconds, "speech_seconds": 2, "words": words,
			"diarization": map[string]any{"turns": []map[string]any{{"start": 0, "end": upload.seconds, "speaker": "SPEAKER_00"}}}})
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		scope := func(step func(queue.Admitting) error) {
			t.Helper()
			if scopeErr := h.Store.Tenant(ctx, uid, func(sc *queue.Scope) error { return step(sc.Admitting()) }); scopeErr != nil {
				t.Fatal(scopeErr)
			}
		}
		capture := origin + upload.offset
		var chunk session.Chunk
		scope(func(a queue.Admitting) (stepErr error) {
			chunk, _, stepErr = store.Admit(ctx, a, session.Chunk{UID: uid, Key: session.Key(uid, capture, sha256.Sum256(raw)),
				State: session.Pending, Route: session.GPU, CaptureStart: capture, CaptureEnd: capture + upload.seconds,
				Metadata: []byte(`{"conversation_id":"marked","client_device_id":"ios_01234567","source":"omi","language":"multi"}`),
				Object:   session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}})
			return stepErr
		})
		leases, claimErr := store.Claim(ctx, session.GPU, 1, 60, time.Minute)
		if claimErr != nil || len(leases) != 1 {
			t.Fatalf("claim: %+v %v", leases, claimErr)
		}
		scope(func(a queue.Admitting) error {
			if granted, grantErr := store.Authorize(ctx, a, chunk.Key, leases[0].Reservation()); grantErr != nil || !granted {
				t.Fatalf("grant: %v %v", granted, grantErr)
			}
			_, settleErr := store.Settle(ctx, a, chunk.Key, leases[0].Reservation(), session.Result{Payload: raw, SpeechSeconds: 2, Paid: true})
			return settleErr
		})
		// The first call binds the conversation, the second writes the transcript.
		for range 2 {
			scope(func(a queue.Admitting) error {
				return store.Publish(ctx, a, chunk.SessionID, now.Add(time.Minute), writer)
			})
		}
	}
	docs, err := owner.Collection("conversations").Documents(ctx).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	if len(docs) != 1 || docs[0].Data()["sync_batch_session_revision"] == nil {
		t.Fatalf("upload must publish into its own conversation, got %d conversations", len(docs))
	}
	wire, err := json.Marshal(map[string]any{"base64": docs[0].Data()["transcript_segments"]})
	if err != nil {
		t.Fatal(err)
	}
	decoded, err := codec.Decode(uid, crypt.Transcript{Segments: wire, Compressed: true})
	if err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(decoded)
	if err != nil {
		t.Fatal(err)
	}
	var transcript []struct {
		Text  string  `json:"text"`
		Start float64 `json:"start"`
		End   float64 `json:"end"`
	}
	if err = json.Unmarshal(encoded, &transcript); err != nil {
		t.Fatal(err)
	}
	var out []string
	for _, segment := range transcript {
		t.Logf("%.2f-%.2f %s", segment.Start, segment.End, segment.Text)
		out = append(out, strings.Fields(strings.ToLower(strings.NewReplacer(".", "", ",", "").Replace(segment.Text)))...)
	}
	return out
}

// Python's lineage marker no longer keeps this upload out (go_session_intake.moved_owner_route).
// Its text must replace the live and earlier sync text it covers, whatever their small clock error.
func TestMarkedConversationUploadNeitherRepeatsNorLosesWords(t *testing.T) {
	stored := []map[string]any{
		{"id": "live-1", "text": "alpha bravo", "start": 2.0, "end": 4.0, "speaker": "SPEAKER_00", "stt_provider": "live"},
		{"id": "sync-1", "text": "charlie delta", "start": 11.0, "end": 13.0, "speaker": "SPEAKER_00", "speaker_id_scope": "sync:earlier"},
		{"id": "live-2", "text": "yankee zulu", "start": 25.0, "end": 27.0, "speaker": "SPEAKER_00", "stt_provider": "live"},
	}
	want := []string{"alpha", "bravo", "missed", "charlie", "delta", "yankee", "zulu"}
	for _, shift := range []float64{-.4, 0, .4} {
		got := publishMarked(t, stored, markedUpload{offset: 1 + shift, seconds: 15, words: []markedWord{
			{"alpha", 1, 2}, {"bravo", 2, 3}, {"missed", 6, 7}, {"charlie", 10, 11}, {"delta", 11, 12},
		}})
		if !slices.Equal(got, want) {
			t.Errorf("shift %.1f: got %v, want %v", shift, got, want)
		}
	}
}
