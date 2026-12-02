package conversations_test

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestSyncFinalizationCanonicalizesLegacyTranscriptText(t *testing.T) {
	t.Parallel()
	row := readFixture(t).Rows["standard_list"]
	row["transcript_segments"] = []any{
		map[string]any{"id": "empty", "text": "\t\u00a0", "speaker": "SPEAKER_01", "start": 0, "end": 1},
		map[string]any{"id": "speech", "text": "\x1c  words  inside\u3000", "is_user": true, "start": 1, "end": 2},
	}
	b, s, g := open(t)
	ref := seed(t, b, "legacy-sync-whitespace", row)
	before, err := s.Load(t.Context(), g, ref)
	if err != nil {
		t.Fatal(err)
	}
	patch := conversations.Finalization{Status: new(conversations.Completed), SyncFieldMask: true}
	if applyErr := s.ApplyFinalization(t.Context(), g, before.Revision, patch); applyErr != nil {
		t.Fatal(applyErr)
	}
	stored := read(t, b, ref)
	if _, ok := stored["transcript_segments"].([]byte); !ok || stored["transcript_segments_compressed"] != true {
		t.Fatal("expected compressed standard transcript bytes and marker")
	}
	after, err := s.Load(t.Context(), g, ref)
	if err != nil {
		t.Fatal(err)
	}
	want := segmentFields(t, before.Transcript)
	want[0]["text"], want[1]["text"] = "", "words  inside"
	assertJSON(t, segmentFields(t, after.Transcript), want)

	if err := s.ApplyFinalization(t.Context(), g, before.Revision, patch); !errors.Is(err, conversations.ErrChanged) {
		t.Fatalf("stale source revision returned %v", err)
	}
}

func TestSyncFinalizationKeepsUpstreamArrivalAndIndexesRecordingScopes(t *testing.T) {
	t.Parallel()
	row := readFixture(t).Rows["standard_list"]
	arrival := time.Date(2026, 1, 2, 10, 0, 0, 0, time.UTC)
	row["arrival_at"] = arrival
	row["transcript_segments"] = []any{
		map[string]any{"id": "speech", "text": "words", "speaker_id_scope": "stream:1", "start": 0, "end": 1},
	}
	b, s, g := open(t)
	ref := seed(t, b, "sync-upstream-arrival", row)
	before, err := s.Load(t.Context(), g, ref)
	if err != nil {
		t.Fatal(err)
	}
	scopes, err := conversations.RecordingSpeakerScopes(before.Transcript)
	if err != nil {
		t.Fatal(err)
	}
	patch := conversations.Finalization{
		Status:               new(conversations.Completed),
		SyncFieldMask:        true,
		SyncSourceProjection: &finalization.SyncSourceProjection{ArrivalAt: new(arrival.Add(time.Hour))},
		SyncSpeakerScopes:    scopes,
	}
	if err := s.ApplyFinalization(t.Context(), g, before.Revision, patch); err != nil {
		t.Fatal(err)
	}
	stored := read(t, b, ref)
	if got := stored["arrival_at"]; got != arrival {
		t.Fatalf("arrival_at = %v, want upstream %v", got, arrival)
	}
	assertJSON(t, stored["recording_speaker_scopes"], []string{"stream:1"})
	if _, exists := stored["recording_speaker_scopes_at_creation"]; exists {
		t.Fatal("finalization forged scope creation provenance")
	}
}
