package batchconv

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A live line crosses the join of two chunks. Whichever finishes first, no word may be
// lost while only one is published, and none may repeat once both are.
func TestSessionLineAcrossChunksSurvivesEitherFinishOrder(t *testing.T) {
	for _, first := range []int{0, 1} {
		db := docstoretest.Open(t)
		ctx := t.Context()
		user := db.Raw.Collection("users").Doc(testSessionOwner)
		if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
			t.Fatal(err)
		}
		live := user.Collection("conversations").Doc("live")
		if _, err := live.Set(ctx, map[string]any{
			"id": "live", "client_device_id": "ios_01234567", "recording": true, "status": "processing",
			"data_protection_level": "standard", "started_at": time.Unix(100, 0), "finished_at": time.Unix(130, 0),
			"transcript_segments": []any{map[string]any{"id": "crossing", "text": "one two three four", "start": 8.0, "end": 12.0, "speaker": "SPEAKER_00"}},
		}); err != nil {
			t.Fatal(err)
		}
		writer := testSessionWriter(t, db, map[string]int{})
		a := queuetest.Admitting(t, testSessionOwner)
		row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 120, Revision: 1}
		row.Metadata.ClientDeviceID = "ios_01234567"
		match := "live"
		row.DeviceTarget = &match
		target, err := writer.Initialize(ctx, a, row)
		if err != nil || target.ID != "live" {
			t.Fatalf("initialize: %+v %v", target, err)
		}
		row.ConversationID, row.Live = target.ID, target.Live
		chunks := []session.Chunk{
			edgeChunk(t, row, 100, edgeWord{"one", 8}, edgeWord{"two", 9}),
			edgeChunk(t, row, 110, edgeWord{"three", 0}, edgeWord{"four", 1}),
		}
		for step, finished := range [][]session.Chunk{{chunks[first]}, chunks, chunks} {
			row.Revision = int64(step + 1)
			if err = writer.Flush(ctx, a, row, finished); err != nil {
				t.Fatal(err)
			}
			snap, readErr := live.Get(ctx)
			if readErr != nil {
				t.Fatal(readErr)
			}
			logical, decodeErr := decode(writer.Codec, row.UID, snap.Data())
			if decodeErr != nil {
				t.Fatal(decodeErr)
			}
			var words []string
			for _, raw := range asSegments(logical[transcriptField]) {
				segment, ok := raw.(map[string]any)
				if !ok {
					t.Fatalf("segment: %T", raw)
				}
				words = append(words, strings.Fields(strings.ToLower(value[string](segment, "text")))...)
			}
			want := []string{"one", "two", "three", "four"}
			for _, word := range want {
				if !slices.Contains(words, word) {
					t.Fatalf("first %d, step %d: lost %q from %v", first, step, word, words)
				}
			}
			if step > 0 && !slices.Equal(words, want) {
				t.Fatalf("first %d, step %d: got %v, want %v", first, step, words, want)
			}
		}
	}
}

type edgeWord struct {
	text  string
	start float64
}

func edgeChunk(t *testing.T, row session.Session, capture float64, words ...edgeWord) session.Chunk {
	t.Helper()
	wire := make([]map[string]any, len(words))
	for i, word := range words {
		wire[i] = map[string]any{"word": word.text, "timestamp": []float64{word.start, word.start + 1}}
	}
	raw, err := json.Marshal(map[string]any{"audio_seconds": 10, "speech_seconds": 2, "words": wire,
		"diarization": map[string]any{"turns": []map[string]any{{"start": 0, "end": 10, "speaker": "SPEAKER_00"}}}})
	if err != nil {
		t.Fatal(err)
	}
	return session.Chunk{UID: row.UID, Key: session.IdempotencyKey(strings.Repeat("k", int(capture)-99)), SessionID: row.ID,
		State: session.Complete, CaptureStart: capture, CaptureEnd: capture + 10, SpeechSeconds: 2, Result: raw}
}
