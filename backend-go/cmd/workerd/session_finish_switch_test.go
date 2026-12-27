package main

import (
	"log/slog"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func configureFinish(t *testing.T, f *recordFixture, mode string) {
	t.Helper()
	env := preflightFullEnv()
	if mode != "" {
		env["GO_BATCH_FINISH_UNAVAILABLE"] = mode
	}
	cfg, err := readConfig(envLookup(env), false)
	if err != nil {
		t.Fatal(err)
	}
	cfg.configureSessionStore(f.store, slog.Default())
	if f.store.FinishUnavailable != (mode == "on") {
		t.Fatal("inconsistent Finish configuration")
	}
}

// Same outcomes as the main worker before notices. Exercise the runtime
// parser and both settlement paths, then let the publisher and repair run.
func TestFinishSwitch(t *testing.T) {
	for _, mode := range []string{"", "off", "invalid", "on"} {
		for _, terminal := range []bool{false, true} {
			t.Run(mode+"/"+map[bool]string{true: "failed", false: "heard"}[terminal], func(t *testing.T) {
				f := retryRecording(t)
				configureFinish(t, f, mode)
				ctx := t.Context()
				f.edit("recording", map[string]any{"transcript_segments": []any{}, "status": "completed", "has_content": false})
				if terminal {
					for _, sec := range []float64{4, 0, 0} {
						retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
							return f.runtime.gpu.fail(ctx, a, k, token, false, &sec, &batch.SettlementReceipt{})
						})
					}
				} else {
					retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
						seconds := 4.0
						wire := &batch.ResultReceipt{Outcome: rules.NoRecoverableSpeech, SpeechSeconds: &seconds}
						result, err := speechResult([]byte(`{"audio_seconds":6,"speech_seconds":4,"words":[]}`), 6, wire)
						if err != nil {
							return err
						}
						part, err := f.store.Lookup(ctx, a, k)
						if err != nil {
							return err
						}
						return f.runtime.gpu.commitGPU(ctx, a, part, token, wire, result, &batch.SettlementReceipt{})
					})
				}
				publishRetryParts(t, f)
				f.runtime.purger.gate = eraseGate(f.db.Store)
				calls := 0
				f.runtime.finishCopies = checkFinishCopies(func([]session.Chunk) ([]bool, error) { calls++; return []bool{true}, nil })
				if !terminal {
					f.edit("recording", map[string]any{"v3_finish_requested": map[string]any{"at": time.Now().UTC(), "path": "finalization_job"}})
				}
				finishLap(t, f)
				finishLap(t, f)
				row := f.recording()
				on := mode == "on"
				silent := !on && !terminal
				if (row["v3_manual_end"] == true) != silent || (row["record_transcription_empty"] != nil) != silent ||
					(row["v3_transcript_unavailable"] == true) != on || (row["v3_pending"] == true) != (silent || on) || calls != map[bool]int{true: 1}[on] {
					t.Fatalf("end=%v empty=%v unavailable=%v pending=%v copies=%d", row["v3_manual_end"], row["record_transcription_empty"], row["v3_transcript_unavailable"], row["v3_pending"], calls)
				}
			})
		}
	}
}
