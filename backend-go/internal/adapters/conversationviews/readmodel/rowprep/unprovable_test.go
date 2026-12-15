package rowprep

import (
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// A stored blob Go cannot prove (readmodel.ErrUnprovable) is one Python may well decode, so its
// fallback to an empty value is not Python's answer: the row fails with the typed error. Any
// other read error keeps Python's fallback. One test per site that reveals a JSON blob.

const (
	unprovableBlob = "blob Go cannot prove"
	unreadableBlob = "blob nobody can read"
)

func blobReveal(raw any, _ bool) (any, error) {
	switch raw {
	case unprovableBlob:
		return nil, fmt.Errorf("reveal: %w", readmodel.ErrUnprovable)
	case unreadableBlob:
		return nil, errors.New("reveal: not zlib")
	}
	return raw, nil
}

func blobRow(field string, blob any) readmodel.Stored {
	fields := map[string]any{
		"id":     "conv-1",
		"status": "completed",
		"transcript_segments": []any{map[string]any{
			"id": "seg-0", "text": "hi", "speaker_id": int64(1), "start": 0.0, "end": 1.0,
			"translations": []any{map[string]any{"lang": "es", "text": "hola"}},
		}},
		"has_transcript_corrections":    true,
		"transcript_correction_overlay": map[string]any{"sealed": "doc"},
		field:                           blob,
	}
	if field == "manual_speaker_assignments" {
		fields["manual_speaker_assignments_compressed"] = true
	}
	return readmodel.Stored{ID: "conv-1", Fields: fields}
}

func prepareBlob(t *testing.T, field string, blob any) (readmodel.Row, error) {
	t.Helper()
	stored := blobRow(field, blob)
	transcript := readmodel.Transcript{
		Form: "inline", Outcome: "ok", Segments: asList(stored.Fields["transcript_segments"]),
	}
	facts := readmodel.OwnerFacts{
		TimeZone:          func() (*string, error) { zone := "UTC"; return &zone, nil },
		SuggestableVoices: func() (map[string]bool, error) { return map[string]bool{}, nil },
		Overlay:           func(string, any) ([]any, error) { return []any{}, nil },
	}
	row, present, err := Prepare(stored, transcript, "owner-synthetic-1", crypt.New(testSecret), blobReveal, facts,
		time.Date(2026, 12, 15, 6, 0, 0, 0, time.UTC))
	if err == nil && !present {
		t.Fatal("row read as None")
	}
	return row, err
}

func TestUnprovableManualSpeakerAssignmentsFailTheRow(t *testing.T) {
	if _, err := prepareBlob(t, "manual_speaker_assignments", unprovableBlob); !errors.Is(err, readmodel.ErrUnprovable) {
		t.Fatalf("an unprovable receipt was served (err %v); Python may apply it", err)
	}
	row, err := prepareBlob(t, "manual_speaker_assignments", unreadableBlob)
	if err != nil || len(asMap(row["manual_speaker_assignments"])) != 0 {
		t.Fatalf("an unreadable receipt reads as {} in Python; Go answered %v, %v", row["manual_speaker_assignments"], err)
	}
}

func TestUnprovableMatchScoresFailTheRow(t *testing.T) {
	if _, err := prepareBlob(t, fieldMatchScores, unprovableBlob); !errors.Is(err, readmodel.ErrUnprovable) {
		t.Fatalf("unprovable match scores were dropped (err %v); Python may keep them", err)
	}
	row, err := prepareBlob(t, fieldMatchScores, unreadableBlob)
	if _, kept := row[fieldMatchScores]; err != nil || kept {
		t.Fatalf("unreadable match scores are dropped in Python; Go answered kept=%v, %v", kept, err)
	}
}

func TestUnprovableTranslationMaterializationsFailTheRow(t *testing.T) {
	if _, err := prepareBlob(t, "translation_materializations", unprovableBlob); !errors.Is(err, readmodel.ErrUnprovable) {
		t.Fatalf("unprovable materializations were read as {} (err %v); Python may use them", err)
	}
	row, err := prepareBlob(t, "translation_materializations", unreadableBlob)
	if err != nil {
		t.Fatalf("unreadable materializations read as {} in Python; Go failed: %v", err)
	}
	segment := asMap(asList(row["transcript_segments"])[0])
	if len(asList(segment["translations"])) != 1 || segment["original_text"] != "hi" {
		t.Fatalf("with no materialization an uncorrected translation stays; Go served %v", segment)
	}
}

// TestUnprovableTranscriptFailsTheRow: storedcodec's "unprovable" outcome is ErrUnprovable, a
// counted refusal, never errPython (a 500) and never an empty transcript.
func TestUnprovableTranscriptFailsTheRow(t *testing.T) {
	stored := blobRow("unused_field", nil)
	facts := readmodel.OwnerFacts{
		TimeZone:          func() (*string, error) { zone := "UTC"; return &zone, nil },
		SuggestableVoices: func() (map[string]bool, error) { return map[string]bool{}, nil },
		Overlay:           func(string, any) ([]any, error) { return []any{}, nil },
	}
	_, _, err := Prepare(stored, readmodel.Transcript{Form: "compressed", Outcome: "unprovable"}, "owner-synthetic-1",
		crypt.New(testSecret), blobReveal, facts, time.Date(2026, 12, 15, 6, 0, 0, 0, time.UTC))
	if !errors.Is(err, readmodel.ErrUnprovable) || errors.Is(err, errPython) {
		t.Fatalf("unprovable transcript: %v; want readmodel.ErrUnprovable only", err)
	}
}
