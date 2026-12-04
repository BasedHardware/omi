package main

import (
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestVendorResultUsesAcousticSpeechSeconds(t *testing.T) {
	spans := []session.SpeechSpan{{Start: .25, End: .75}, {Start: 1, End: 2}}
	seconds, err := session.SpeechLength(spans, 3)
	if err != nil {
		t.Fatal(err)
	}
	result, err := vendorResult(speech.Transcript{Utterances: []speech.Utterance{
		{Text: "word", Start: .3, End: .4, Speaker: "SPEAKER_00"},
	}}, 3, seconds, spans, "modulate")
	if err != nil || !result.Paid || result.SpeechSeconds != 1.5 {
		t.Fatalf("vendor settlement: %+v %v", result, err)
	}
	var wire struct {
		Recovery int                  `json:"recovery_version"`
		Spans    []session.SpeechSpan `json:"speech_spans"`
	}
	if err := json.Unmarshal(result.Payload, &wire); err != nil || wire.Recovery != 1 || len(wire.Spans) != 2 {
		t.Fatalf("vendor material: %+v %v", wire, err)
	}
}
