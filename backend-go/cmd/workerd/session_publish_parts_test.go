package main

import (
	"net/http"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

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
