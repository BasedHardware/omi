package speakerstore

import (
	"errors"
	"math"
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

func TestPersonLaxScalars(t *testing.T) {
	for _, tc := range []struct {
		key         string
		input, want any // nil want means validation failure
	}{
		{"pinned", "true", true}, {"pinned", 1, true}, {"pinned", "1", true},
		{"pinned", int64(0), false}, {"pinned", 1.0, true}, {"pinned", "OfF", false},
		{"pinned", []byte("y"), true}, {"pinned", 2, nil}, {"pinned", " true ", nil},
		{"pinned", "1.0", nil}, {"pinned", nil, nil}, {"pinned", 0.5, nil},
		{"speech_samples_version", "3", int64(3)}, {"speech_samples_version", 3.0, int64(3)},
		{"speech_samples_version", " +1_000.00 ", int64(1000)}, {"speech_samples_version", true, int64(1)},
		{"speech_samples_version", nil, nil}, {"speech_samples_version", "1e2", nil},
		{"speech_samples_version", "1__2", nil}, {"speech_samples_version", "1.1", nil},
		{"speech_samples_version", 1.5, nil}, {"speech_samples_version", math.NaN(), nil},
		{"speech_samples_version", math.Inf(1), nil}, {"speech_samples_version", 0x1p63, nil},
		{"conversation_count", "-2", int64(-2)}, {"auto_conversation_count", 2.0, int64(2)},
		{"labels_to_confirm", "4", int64(4)}, {"labels_to_confirm", "4.", nil},
	} {
		view, err := projectPerson(fields{"name": "P", "confidence": "unknown", tc.key: tc.input}, "id")
		if tc.want == nil {
			if !errors.Is(err, speakers.ErrPersonMissing) {
				t.Errorf("%s=%v: expected rejection, got %v", tc.key, tc.input, err)
			}
		} else if err != nil || view[tc.key] != tc.want {
			t.Errorf("%s=%v: got %v, %v, want %v", tc.key, tc.input, view[tc.key], err, tc.want)
		}
	}
}
