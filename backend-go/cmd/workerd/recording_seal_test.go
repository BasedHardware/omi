package main

import (
	"bytes"
	"log/slog"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"
)

func TestInvalidRepairHoldStopsSealingLoudly(t *testing.T) {
	const manifest = `{"version":1,"revision":"r1","paths":["users/private-uid/conversations/c1"]}`
	on := config{recordingSeal: true, recordingShadow: true}
	for _, tc := range []struct {
		name, revision, manifest string
		cfg                      config
		seals                    bool
		invalid                  float64
	}{
		{name: "no hold", cfg: on, seals: true},
		{name: "valid hold", revision: "r1", manifest: manifest, cfg: on, seals: true},
		{name: "stale revision", revision: "r2", manifest: manifest, cfg: on, invalid: 1},
		{name: "revision without manifest", revision: "r1", cfg: on, invalid: 1},
		{name: "manifest without revision", manifest: manifest, cfg: on, invalid: 1},
		{name: "sealing off", revision: "r2", manifest: manifest},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("RECORD_REPAIR_HOLD_REVISION", tc.revision)
			t.Setenv("RECORD_REPAIR_HOLD_MANIFEST_JSON", tc.manifest)
			registry, logs := prometheus.NewRegistry(), new(bytes.Buffer)
			sealer := newRecordingSealer(tc.cfg, nil, registry, slog.New(slog.NewTextHandler(logs, nil)))
			if (sealer != nil) != tc.seals {
				t.Fatalf("seals=%t, want %t", sealer != nil, tc.seals)
			}
			families, err := registry.Gather()
			if err != nil || len(families) != 1 || families[0].GetName() != "omi_go_batch_record_repair_hold_invalid" {
				t.Fatalf("metrics %v err=%v", families, err)
			}
			if got := families[0].GetMetric()[0].GetGauge().GetValue(); got != tc.invalid {
				t.Fatalf("invalid gauge=%v, want %v", got, tc.invalid)
			}
			if loud := strings.Contains(logs.String(), "level=ERROR"); loud != (tc.invalid == 1) {
				t.Fatalf("error logged=%t: %s", loud, logs)
			}
			if tc.invalid == 1 && !strings.Contains(logs.String(), "restore the approved matching repair hold revision and manifest") {
				t.Fatal("missing instructions to restore the approved hold")
			}
			if strings.Contains(logs.String(), "private-uid") {
				t.Fatal("the log names a held owner")
			}
		})
	}
}

func TestWorkerKillSwitchesObeyEveryOffWord(t *testing.T) {
	for _, word := range []string{"false", "0", "no", "off", " OFF "} {
		lookup := func(key string) (string, bool) {
			switch key {
			case "BATCH_PIPELINE_AMBIENT_IDLE_ONLY_ENABLED", "AUDIO_DERIVED_CHUNKS_SKIP_ENABLED":
				return word, true
			case "BUCKET_AUDIO_DERIVED":
				return "derived", true
			}
			return "", false
		}
		var s sessionConfig
		if err := s.readSwitches(lookup); err != nil {
			t.Fatal(err)
		}
		s.readRecordBuckets(lookup)
		if !s.disableAmbientIdleOnly || s.derived != "derived" {
			t.Errorf("%q left a switch on: ambient off=%t derived=%q", word, s.disableAmbientIdleOnly, s.derived)
		}
	}
}
