package main

import (
	"bytes"
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

type providerTrace struct {
	Multi    any    `json:"multi"`
	Config   any    `json:"config"`
	Finalize string `json:"finalize"`
	Steps    []struct {
		Raw     string `json:"raw"`
		Batches any    `json:"batches"`
		Ack     bool   `json:"ack"`
	} `json:"steps"`
}

func TestSonioxReceiveBoundariesMatchPython(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/provider.json")
	if err != nil {
		t.Fatal(err)
	}
	var fixture providerTrace
	if err = json.Unmarshal(data, &fixture); err != nil || len(fixture.Steps) == 0 {
		t.Fatalf("fixture: %v", err)
	}
	for language, config := range map[string]any{"en": fixture.Config, "multi": fixture.Multi} {
		t.Run(language, func(t *testing.T) { t.Parallel(); checkProviderTrace(t, language, config, fixture) })
	}
}

func checkProviderTrace(t *testing.T, language string, want any, fixture providerTrace) {
	t.Helper()
	now := time.Time{}
	zero := 0
	policy := soniox.Policy{Mode: "replay_only", Percent: &zero, Language: language}
	stream, cfg, err := soniox.Open(policy, func(time.Time) bool { return true }, now)
	var config any
	if err != nil || cfg.Binary || json.Unmarshal(cfg.Data, &config) != nil || !sameProviderJSON(config, want) {
		t.Fatal("config")
	}
	pcm := make([]byte, 32000)
	audio, err := stream.Audio(now, pcm)
	if err != nil || !audio.Binary || !bytes.Equal(audio.Data, pcm) {
		t.Fatal("audio")
	}
	final, err := stream.Finalize(now)
	if err != nil || final.Binary || string(final.Data) != fixture.Finalize {
		t.Fatal("finalize")
	}
	for i, step := range fixture.Steps {
		result, recvErr := stream.Receive(now, []byte(step.Raw))
		if recvErr != nil || result.Checkpoint != step.Ack || result.Finished != (i == len(fixture.Steps)-1) {
			t.Fatalf("control at frame %d: %v", i, recvErr)
		}
		// No callback is an empty list in the Python transport trace.
		if result.Batches == nil {
			result.Batches = [][]soniox.Segment{}
		}
		raw, e := json.Marshal(result.Batches)
		var got any
		if e != nil || json.Unmarshal(raw, &got) != nil || !sameProviderJSON(got, step.Batches) {
			t.Fatalf("callbacks at frame %d: %s, want %v", i, raw, step.Batches)
		}
	}
}

func sameProviderJSON(a, b any) bool {
	x, err := json.Marshal(a)
	y, other := json.Marshal(b)
	return err == nil && other == nil && bytes.Equal(x, y)
}
