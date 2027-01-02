package main

import (
	"encoding/hex"
	"encoding/json"
	"math/rand/v2"
	"net/http"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The tests here and the others with transcripts large enough for parts run serially: a publication
// has 4 seconds, which several of them at once can use up in a busy emulator.
func TestNativePublicationIntoParts(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	f.settle()
	// Another writer has moved the recording into parts before publication.
	start := time.Unix(recordCapture, 0).UTC()
	lines := make([]any, 120)
	for i := range lines {
		lines[i] = map[string]any{"id": strconv.Itoa(i), "start": float64(i), "end": float64(i) + .75, "text": "preview " + strconv.Itoa(i), "speaker": "SPEAKER_00", "speaker_id": int64(0)}
	}
	parts, err := transcriptparts.Prepare(f.codec, f.uid, "recording", lines, nil, start)
	if err != nil {
		t.Fatal(err)
	}
	ref := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording")
	for id, blob := range parts.Blobs {
		if _, err := ref.Collection(transcriptparts.Collection).Doc(id).Set(ctx, map[string]any{"blob": blob}); err != nil {
			t.Fatal(err)
		}
	}
	stored := f.recording()
	stored["data_protection_level"] = "enhanced"
	stored["finished_at"] = start.Add(120 * time.Second)
	stored["transcript_segments"], stored["transcript_segments_compressed"] = parts.Manifest, true
	stored[transcriptparts.PresentField], stored[transcriptparts.TrackedField] = true, transcriptparts.Tracked(parts.Live)
	if _, err := ref.Set(ctx, stored); err != nil {
		t.Fatal(err)
	}
	b := partsBench{db: f.db, writer: f.runtime.writer}
	row := session.Session{UID: f.uid, ConversationID: "recording"}
	if got := b.read(t, row); len(got) != len(lines) {
		t.Fatal("fixture unreadable")
	}
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if state := f.state(); state.dirty || state.flushed != state.revision {
		t.Fatalf("publication still pending: %+v", state)
	}
	got := b.read(t, row)
	if len(got) != 115 || as[map[string]any](t, got[0])["text"] != "Batch words." {
		t.Fatalf("expected one replacement and 114 later lines, got %d lines", len(got))
	}
	for i, line := range got[1:] {
		if as[map[string]any](t, line)["text"] != "preview "+strconv.Itoa(i+6) {
			t.Fatalf("later line %d changed", i+6)
		}
	}
	if _, ok := b.children(t, row)[transcriptparts.MarkerID]; !ok {
		t.Fatal("no retirement marker for the replaced part")
	}
}

// The native replacement also starts parts, so it must refuse the same rows as a session does.
func TestAudioCleanupKeepsANativeRecordingOutOfParts(t *testing.T) {
	lines := make([]any, 620)
	rng := rand.New(rand.NewPCG(7, 9))
	for i := range lines {
		text := make([]byte, 500)
		for j := range text {
			text[j] = byte(rng.UintN(256))
		}
		at := 10 + float64(i)/100
		lines[i] = map[string]any{"id": strconv.Itoa(i), "start": at, "end": at + .005, "text": hex.EncodeToString(text), "speaker": "SPEAKER_00", "speaker_id": int64(0)}
	}
	raw, err := json.Marshal(lines)
	if err != nil {
		t.Fatal(err)
	}
	for _, mark := range []string{"", "v3_audio_purge_pending", "v3_audio_erased"} {
		t.Run("mark "+mark, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			f.runtime.records.writer.PartsEnabled = func(string) bool { return true }
			if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
				t.Fatalf("native admission = %d", code)
			}
			f.settle()
			stored := f.recording()
			stored["data_protection_level"], stored["transcript_segments_compressed"] = "enhanced", true
			var err error
			if stored["transcript_segments"], err = f.codec.ProtectJSON(f.uid, raw, true); err != nil {
				t.Fatal(err)
			}
			if mark != "" {
				stored[mark] = true
			}
			if _, err := f.db.Raw.Doc("users/"+f.uid+"/conversations/recording").Set(ctx, stored); err != nil {
				t.Fatal(err)
			}
			// Exercise the native writer under the test context. The scheduler's
			// four-second deadline can expire encoding this large fixture under -race.
			for range 2 { // The first pass binds the session.
				f.scope(func(a queue.Admitting) error {
					return f.store.Publish(ctx, a, f.sid, time.Now(), f.runtime.records.writer)
				})
			}
			b, row := partsBench{db: f.db, writer: f.runtime.writer}, session.Session{UID: f.uid, ConversationID: "recording"}
			if got := b.read(t, row); len(got) != len(lines)+1 || as[map[string]any](t, got[0])["text"] != "Batch words." {
				t.Fatalf("%d lines", len(got))
			}
			if inParts := transcriptparts.Is(f.recording()["transcript_segments"]); inParts != (mark == "") {
				t.Fatalf("stored in parts = %v", inParts)
			}
		})
	}
}
