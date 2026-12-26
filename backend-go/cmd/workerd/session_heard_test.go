package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// failureWire is an attempt's failure as the GPU worker reports it: the voice detector's receipt with its seconds.
func failureWire(t *testing.T, c session.Chunk, token string, speech *float64) map[string]any {
	t.Helper()
	job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: c.UID, Epoch: 1, SegmentID: string(c.Key)})
	if err != nil {
		t.Fatal(err)
	}
	wire := map[string]any{"version": batchComputeVersion, "owner_id": c.UID, "engine_epoch": 1, "segment_id": string(c.Key),
		"job_key": job.Key, "token": token}
	if speech != nil {
		wire["measured_held_vad_speech_seconds"] = *speech
		wire["worker_vad_receipt"] = map[string]any{"state": "measured", "version": 1, "sample_rate_hz": 16000,
			"captured_samples": int64((c.CaptureEnd - c.CaptureStart) * 16000), "speech_samples": int64(*speech * 16000), "input_uri_sha256": inputHash(c)}
	}
	return wire
}

func postFailure(t *testing.T, gpu sessionGPU, wire map[string]any) int {
	t.Helper()
	body, err := json.Marshal(wire)
	if err != nil {
		t.Fatal(err)
	}
	reply := httptest.NewRecorder()
	batchRequest((batchComputeEndpoint{compute: gpu}).fail)(reply, httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/fail", bytes.NewReader(body)))
	return reply.Code
}

// failOnce lets one GPU attempt fail with what it heard. A repeated report changes nothing.
func (f *handoverFixture) failOnce(speech *float64, terminal bool) {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET ready_at=now()")
	report := f.claimGPU(nil)
	wire := failureWire(f.t, f.want(session.Reserved, session.GPU), fmt.Sprint(report.Lease.Token), speech)
	if terminal {
		wire["worker_failure"] = map[string]string{"stage": "assemble_words", "reason": "empty_asr"}
	}
	for _, want := range []int{http.StatusOK, http.StatusConflict} {
		if code := postFailure(f.t, f.gpu, wire); code != want {
			f.t.Fatalf("failure report: HTTP %d, want %d", code, want)
		}
	}
}

// Speech that one attempt measured stays known until the chunk ends or its audio is replaced.
func TestALaterAttemptThatHearsLessDoesNotPassForSilence(t *testing.T) {
	for name, tc := range map[string]struct {
		heard    []*float64
		terminal bool // The last attempt ends the chunk, whatever attempts are left.
		replaced bool // A new upload replaced the audio before the last attempt.
		spoken   float64
	}{
		"at the last attempt":        {heard: []*float64{new(4.0), new(.9), new(.9)}, spoken: 4},
		"at a terminal failure":      {heard: []*float64{new(4.0), new(0.0)}, terminal: true, spoken: 4},
		"between two quiet attempts": {heard: []*float64{new(.2), new(1.0), new(.2)}, spoken: 1},
		"last attempt without one":   {heard: []*float64{new(.2), new(.2), nil}, spoken: 10},
		"every attempt was quiet":    {heard: []*float64{new(.9), nil, new(.2)}},
		"of audio that was replaced": {heard: []*float64{new(4.0), new(.9)}, terminal: true, replaced: true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			for i, speech := range tc.heard {
				last := i == len(tc.heard)-1
				if last && tc.replaced {
					f.exec("UPDATE session_chunks SET object_generation=object_generation+1")
				}
				f.failOnce(speech, last && tc.terminal)
			}
			if tc.spoken == 0 {
				f.want(session.Complete, session.GPU)
				return
			}
			var meta session.Metadata
			row := f.want(session.Pending, session.Modulate)
			if err := json.Unmarshal(row.Metadata, &meta); err != nil || len(meta.GPUHandover) != 1 || meta.GPUHandover[0].End != tc.spoken {
				t.Fatalf("handed over %s: %v", row.Metadata, err)
			}
		})
	}
}

// A receipt that is incomplete, about another input or at odds with itself measures nothing, so a vendor decides.
func TestAFailureWithoutACompleteReceiptIsNotSilence(t *testing.T) {
	for name, change := range map[string]func(wire, receipt map[string]any){
		"empty receipt": func(wire, _ map[string]any) { wire["worker_vad_receipt"] = map[string]any{} },
		"receipt alone": func(wire, _ map[string]any) { delete(wire, "measured_held_vad_speech_seconds") },
		"empty receipt alone": func(wire, _ map[string]any) {
			delete(wire, "measured_held_vad_speech_seconds")
			wire["worker_vad_receipt"] = map[string]any{}
		},
		"not measured":          func(_, receipt map[string]any) { receipt["state"] = "unavailable" },
		"another version":       func(_, receipt map[string]any) { receipt["version"] = 2 },
		"another sample rate":   func(_, receipt map[string]any) { receipt["sample_rate_hz"] = 8000 },
		"no captured samples":   func(_, receipt map[string]any) { delete(receipt, "captured_samples") },
		"another length":        func(_, receipt map[string]any) { receipt["captured_samples"] = 16000 },
		"another input":         func(_, receipt map[string]any) { receipt["input_uri_sha256"] = strings.Repeat("0", 64) },
		"other seconds":         func(_, receipt map[string]any) { receipt["speech_samples"] = 64000 },
		"negative seconds":      func(wire, _ map[string]any) { wire["measured_held_vad_speech_seconds"] = -1 },
		"more than the capture": func(wire, _ map[string]any) { wire["measured_held_vad_speech_seconds"] = 11 },
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.admit()
			report := f.claimGPU(nil)
			wire := failureWire(t, f.want(session.Reserved, session.GPU), fmt.Sprint(report.Lease.Token), new(0.0))
			wire["worker_failure"] = map[string]string{"stage": "vad_windows", "reason": "vad_nonfinite"}
			receipt, ok := wire["worker_vad_receipt"].(map[string]any)
			if !ok {
				t.Fatal("no receipt to change")
			}
			change(wire, receipt)
			if code := postFailure(t, f.gpu, wire); code != http.StatusOK {
				t.Fatalf("failure report: HTTP %d", code)
			}
			f.want(session.Pending, session.Modulate)
		})
	}
}

// A clean result without words cannot take back speech that a failed attempt heard in the same audio.
func TestAResultWithoutWordsDoesNotTakeBackSpeech(t *testing.T) {
	for name, tc := range map[string]struct {
		heard, speech float64
		outcome       rules.Outcome
		vendor        bool
	}{
		"silence after speech":            {4, 0, rules.Silence, true},
		"nearly silence after speech":     {4, .5, rules.NoRecoverableSpeech, true},
		"silence after a sound":           {.9, 0, rules.Silence, false},
		"speech nobody could write down":  {4, 4, rules.NoRecoverableSpeech, false},
		"silence after nothing was heard": {0, 0, rules.Silence, false},
	} {
		t.Run(name, func(t *testing.T) {
			k := newKeptAudio(t, true)
			k.failOnce(&tc.heard, false)
			k.exec("UPDATE session_chunks SET ready_at=now()")
			report := k.claimGPU(nil)
			object := "results/" + strings.Repeat("0", 32)
			k.seal(object, "result", fmt.Sprintf(`{"audio_seconds":10,"speech_seconds":%v,"words":[]}`, tc.speech))
			report.Action, report.Evidence, report.Lease.JobKey = rules.ComputeComplete, rules.ComputeEvidence{}, "job"
			report.Result = &batch.ResultReceipt{Operation: queue.OperationID("job", "session-transcribe"), Outcome: tc.outcome, SpeechSeconds: &tc.speech,
				Object: batch.ObjectRef{URI: "gs://fixture/" + k.prefix + object, Generation: 7}}
			// The GPU worker accepts no other answer to a result.
			if receipt, err := k.gpu.Settle(t.Context(), report); err != nil || !receipt.Changed || receipt.Disposition != rules.ComputeReady {
				t.Fatalf("result: %+v %v", receipt, err)
			}
			if got := k.bucket.names(); got != k.prefix+"audio" {
				t.Fatalf("objects after the result: %q", got)
			}
			if !tc.vendor {
				k.want(session.Complete, session.GPU)
				return
			}
			k.want(session.Pending, session.Modulate)
			if _, err := k.gpu.Settle(t.Context(), report); !errors.Is(err, session.ErrLease) {
				t.Fatalf("repeated result: %v", err)
			}
			k.vendor(session.Modulate, &countingVendor{words: heardWords()})
			k.want(session.Complete, session.Modulate)
		})
	}
}

// A stopped recording waits for the vendor when an earlier attempt heard speech, and then ends with its words.
func TestARecordingWithSpeechHeardEarlierWaitsForItsWords(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	f.store.SecondTranscriber, f.store.KeepStagedAudio = true, true
	doc := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording")
	stored := f.recording()
	stored["transcript_segments"] = []any{}
	maps.Copy(stored, map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1,
		"record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true, "finalization_job_id": f.finish.JobID, "finalization_revision": 1,
		"v3_native_manual_stop": map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": time.Unix(recordCapture+6, 0).UTC()}})
	if _, err := doc.Set(ctx, stored); err != nil {
		t.Fatal(err)
	}
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatal(code)
	}
	exec := func(query string) {
		if _, err := f.pool.Exec(ctx, query); err != nil {
			t.Fatal(err)
		}
	}
	for _, speech := range []float64{4, .9, .9} {
		exec("UPDATE session_chunks SET ready_at=now()")
		leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
		if err != nil || len(leases) == 0 {
			t.Fatalf("claim: %v %v", leases, err)
		}
		for _, held := range leases {
			f.scope(func(a queue.Admitting) error {
				_, err := f.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation())
				return err
			})
			if code := postFailure(t, f.runtime.gpu, failureWire(t, held.Chunk, held.Reservation(), &speech)); code != http.StatusOK {
				t.Fatalf("failure report: HTTP %d", code)
			}
		}
	}
	publish := func() {
		exec("UPDATE sessions SET last_result_at=now()-interval '1 minute',dirty_since=now()-interval '1 minute' WHERE revision>flushed")
		for range 3 {
			if err := f.runtime.publish(ctx); err != nil {
				t.Fatal(err)
			}
		}
	}
	publish()
	if row := f.recording(); row["v3_manual_end"] == true || row["record_transcription_empty"] != nil {
		t.Fatal("the recording ended without the speech an attempt had heard")
	}
	exec("UPDATE session_chunks SET ready_at=now()")
	f.settleRecordOn(session.Modulate, false)
	publish()
	if row := f.recording(); row["v3_manual_end"] != true || row["has_content"] != true || row["record_transcription_empty"] != nil {
		t.Fatalf("the recording did not end with its words: end %v, content %v", row["v3_manual_end"], row["has_content"])
	}
}
