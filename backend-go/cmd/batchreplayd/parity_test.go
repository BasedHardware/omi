package main

import (
	"context"
	"encoding/json"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestSmokeReplayReachesCheckpoint(t *testing.T) {
	tests := []struct {
		name                 string
		committed, projected int
	}{
		{"s01-three-units", 3, 3},
		{"s02-repeat-upload", 1, 1},
		{"s06-lost-provider-response", 1, 1},
		{"s08-grant-releases-hold", 2, 2},
		{"s09-unfunded-expiry", 0, 0},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			emulator := os.Getenv("FIRESTORE_EMULATOR_HOST")
			if emulator == "" {
				if os.Getenv("TEST_FIRESTORE_REQUIRED") == "1" {
					t.Fatal("Firestore emulator required")
				}
				t.Skip("requires Firestore emulator")
			}
			h := queuetest.Open(t, queuetest.Policy(), batch.Declarations()...)
			k, err := openKernel(t.Context(), h.URL, emulator, emulator)
			replayOK(t, err)
			t.Cleanup(func() { replayOK(t, k.close()) })
			var fixture struct {
				batchstub.Case
				Script []batchstub.Step `json:"script"`
			}
			replayOK(t, json.Unmarshal(readReplayFixture(t, "corpus/S/"+tc.name+".json"), &fixture))
			k.KernelCorpus, err = batchstub.OpenKernelCorpus(fixture.Case, readReplayFixture(t, "fixtures/"+fixture.Timeline()+".json"),
				"0000000000000000000000000000000000000000")
			replayOK(t, err)

			ctx, cancel := context.WithTimeout(t.Context(), 12*time.Second)
			defer cancel()
			for i, step := range fixture.Script {
				if err := k.Step(ctx, step, i); err != nil {
					t.Fatalf("step %d (%s) failed: %v", i, step.Do, err)
				}
			}
			var projected int
			replayOK(t, k.pool.QueryRow(ctx, "SELECT coalesce(sum(projected_sequence),0) FROM batch_owners").Scan(&projected))
			if k.committed != tc.committed || projected != tc.projected {
				t.Fatalf("committed=%d projected=%d", k.committed, projected)
			}
			if tc.name == "s09-unfunded-expiry" {
				var expired int
				replayOK(t, k.pool.QueryRow(ctx, "SELECT count(*) FROM batch_units WHERE state='expired_unfunded'").Scan(&expired))
				if expired != 1 {
					t.Fatalf("expired=%d", expired)
				}
			}
		})
	}
}
