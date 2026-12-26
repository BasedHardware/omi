//go:build cgo && silero && libopus

package main

import (
	"encoding/base64"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
)

func TestDirectLoadsVADIndependentlyOfEdge(t *testing.T) {
	s, _, err := newServer(config{modelPath: "../../../backend/utils/stt/assets/silero_vad.onnx", directPercent: 100}, nil)
	if err != nil || s.model == nil || s.percent != 0 {
		t.Fatalf("direct-only VAD unavailable: %v", err)
	}
	defer s.model.Close()
	dec, err := opusdec.New("opus", 16000)
	if err != nil {
		t.Fatal(err)
	}
	defer closeQuietly(dec)
	packet, err := base64.StdEncoding.DecodeString("SAvkwTbsxYA=")
	if err != nil {
		t.Fatal(err)
	}
	stream := s.model.Stream()
	var probs []float32
	for range 2 {
		pcm, decodeErr := dec.Decode(nil, packet)
		if decodeErr != nil || len(pcm) != 640 {
			t.Fatalf("Opus silence: %v", decodeErr)
		}
		_, probs, err = stream.Append(probs, pcm)
		if err != nil {
			t.Fatal(err)
		}
	}
	if len(probs) != 1 {
		t.Fatalf("unexpected VAD windows: %d", len(probs))
	}
}
