package main

import "testing"

func TestFinishRepairDoesNotUndoGPUHold(t *testing.T) {
	for _, mode := range []string{"deferred", "retry", "terminal", "first"} {
		t.Run(mode, func(t *testing.T) {
			f := retryRecording(t)
			f.edit("recording", map[string]any{"transcript_segments": []any{}})
			settleEmptyPart(t, f, mode)
			if mode == "first" {
				// Only GPUHeard is true. The independent vendor retry flag must not decide this hold.
				var held bool
				err := f.pool.QueryRow(t.Context(), `SELECT COALESCE(metadata->'gpu_held_generation'=to_jsonb(object_generation),false)
					AND NOT (metadata ? 'second_error_due') FROM session_chunks`).Scan(&held)
				if err != nil || !held {
					t.Fatalf("first GPU hold on this copy = %t, %v", held, err)
				}
			}
			publishRetryParts(t, f)
			if row := f.recording(); row["v3_manual_end"] == true || row["record_transcription_empty"] != nil {
				t.Fatal("ended before repair")
			}
			for range 2 {
				if err := f.runtime.repairFinishes(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			if row := f.recording(); row["v3_manual_end"] == true || row["record_transcription_empty"] != nil || f.state().finished {
				t.Fatal("repair turned held audio into silence")
			}
		})
	}
}
