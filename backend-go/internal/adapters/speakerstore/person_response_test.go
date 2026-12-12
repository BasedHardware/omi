package speakerstore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
)

func TestPinPersonPublicProjection(t *testing.T) {
	row := fields{
		"name": "Sample Person", "pinned": true, "pinned_at": frozenTime(), "updated_at": frozenTime(),
		"speech_samples": []any{"sample.wav"}, "speech_samples_version": int64(3),
		"speaker_embedding": []any{float64(0), float64(1)}, "voice_learning_state": "pending",
		"label_evidence": fields{"manual_labels": int64(2), "last_labeled_at": frozenTime()},
		"revision":       int64(9), "is_dismissed": true,
	}
	view, err := projectPerson(row, "person")
	if err != nil {
		t.Fatal(err)
	}
	if view["id"] != "person" || view["voice_readiness"] != "ready" || view["voice_learning_state"] != "learned" ||
		view["confidence"] != "confirmed" || view["labels_to_confirm"] != nil || view["last_labeled_at"] != "2026-01-02T03:04:05Z" {
		t.Fatalf("person projection = %v", view)
	}
	for _, key := range []string{"revision", "label_evidence", "speaker_embedding", "is_dismissed"} {
		if _, exists := view[key]; exists {
			t.Errorf("response included private field %q", key)
		}
	}
	row["speaker_embedding"] = []any{float64(0)}
	view, err = projectPerson(row, "person")
	if err != nil || view["voice_readiness"] != "unknown" || view["confidence"] != "likely" {
		t.Fatalf("zero-vector projection = %v (%v)", view, err)
	}
	delete(row, "name")
	if _, err := projectPerson(row, "person"); !errors.Is(err, speakers.ErrPersonMissing) {
		t.Fatalf("invalid person = %v", err)
	}
}
