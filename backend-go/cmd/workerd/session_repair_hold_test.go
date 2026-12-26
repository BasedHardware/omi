package main

import "testing"

func TestFinishRepairDoesNotUndoGPUHold(t *testing.T) {
	for _, mode := range []string{"deferred", "retry", "terminal", "first"} {
		t.Run(mode, func(t *testing.T) {
			f := retryRecording(t)
			f.edit("recording", map[string]any{"transcript_segments": []any{}})
			settleEmptyPart(t, f, mode)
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
