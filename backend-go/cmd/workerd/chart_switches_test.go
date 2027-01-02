package main

import (
	"os"
	"regexp"
	"testing"
	"time"
)

// The chart's switchedOff list writes one off word per switch. Each word must really turn its switch off.
func TestChartOffWordsTurnSwitchesOff(t *testing.T) {
	chart, err := os.ReadFile("../../deploy/workerd/templates/deployment.yaml")
	if err != nil {
		t.Fatal(err)
	}
	block := regexp.MustCompile(`(?s)\$offWords := dict(.*?)\}\}`).FindSubmatch(chart)
	if block == nil {
		t.Fatal("the chart has no $offWords table")
	}
	readers := map[string]func(lookupEnv) (bool, error){
		"AUDIO_DERIVED_CHUNKS_SKIP_ENABLED": func(l lookupEnv) (bool, error) {
			var s sessionConfig
			s.readRecordBuckets(l)
			return s.derived == "", nil
		},
		"BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED": func(l lookupEnv) (bool, error) {
			var s sessionConfig
			err := s.readSwitches(l)
			return !s.disableAmbientIdleOnly, err
		},
		"CONVERSATION_LLM_INPUT_DEDUPE_ENABLED": func(l lookupEnv) (bool, error) {
			var c config
			err := c.readFinalizationAdapters(l)
			return c.notesDedupe, err
		},
		"GO_BATCH_SESSION_BYOK": sessionBYOK,
		"PIPELINE_LEDGER":       func(l lookupEnv) (bool, error) { return pipelineLedgerTTL(l) > time.Duration(0), nil },
	}
	words := regexp.MustCompile(`"([A-Z_]+)" "([a-z]+)"`).FindAllSubmatch(block[1], -1)
	if len(words) != len(readers) {
		t.Fatalf("chart has %d switches, this test reads %d", len(words), len(readers))
	}
	for _, word := range words {
		name, off := string(word[1]), string(word[2])
		read := readers[name]
		if read == nil {
			t.Errorf("no reader for %s", name)
			continue
		}
		env := map[string]string{"BUCKET_AUDIO_DERIVED": "derived"}
		lookup := func(key string) (string, bool) { v, ok := env[key]; return v, ok }
		if on, err := read(lookup); err != nil || !on {
			t.Errorf("%s unset: on=%v err=%v, want on", name, on, err)
		}
		env[name] = off
		if on, err := read(lookup); err != nil || on {
			t.Errorf("%s=%s: on=%v err=%v, want off", name, off, on, err)
		}
	}
}
