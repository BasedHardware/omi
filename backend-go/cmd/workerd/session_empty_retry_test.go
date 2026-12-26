package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func retryRecording(t *testing.T) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.store.SecondTranscriber = true
	f.edit("recording", map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true, "finalization_job_id": f.finish.JobID, "finalization_revision": 1,
		"v3_native_manual_stop": map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": time.Unix(recordCapture+6, 0).UTC()}})
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatal(code)
	}
	return f
}

func retryGPU(t *testing.T, f *recordFixture, apply func(queue.Admitting, session.IdempotencyKey, string) error) {
	t.Helper()
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, "UPDATE session_chunks SET ready_at=now()"); err != nil {
		t.Fatal(err)
	}
	ls, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
	if err != nil || len(ls) != 1 {
		t.Fatalf("claim count %d, %v", len(ls), err)
	}
	l := ls[0]
	f.sid = l.Chunk.SessionID
	f.scope(func(a queue.Admitting) error {
		ok, err := f.store.Authorize(ctx, a, l.Chunk.Key, l.Reservation())
		if err != nil || !ok {
			t.Fatalf("authorize %v %v", ok, err)
		}
		return apply(a, l.Chunk.Key, l.Reservation())
	})
}

func TestNativeEmptyRetry(t *testing.T) {
	for _, tc := range []struct {
		name                       string
		prior                      []float64
		deferGPU, current, replace bool
		want                       string
	}{
		{name: "first zero"},
		{name: "speech then zeros", prior: []float64{4, 0}, want: "positive"},
		{name: "unknown silence after retry", prior: []float64{0}, want: "unknown"},
		{name: "new copy", prior: []float64{4}, replace: true, want: "unknown"},
		{name: "deferred speech", prior: []float64{4}, deferGPU: true, want: "first"},
		{name: "speech without words", current: true, want: "first"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx := t.Context()
			f := retryRecording(t)
			for _, seconds := range tc.prior {
				retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
					if tc.deferGPU {
						changed, err := f.store.DeferMeasuredGPU(ctx, a, k, token, 0, true)
						if !changed {
							t.Fatal("not deferred", err)
						}
						return err
					}
					state, err := f.store.FailMeasuredGPU(ctx, a, k, token, 3, false, seconds > 0)
					if state != session.Pending {
						t.Fatal(state, err)
					}
					return err
				})
			}
			if tc.replace {
				if _, err := f.pool.Exec(ctx, "UPDATE session_chunks SET object_generation=object_generation+1"); err != nil {
					t.Fatal(err)
				}
			}
			retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
				result := session.Result{Paid: true, GPUHeard: tc.current}
				changed, got, err := f.store.SettleWithRetry(ctx, a, k, token, result)
				if err != nil || !changed || got != tc.want {
					t.Fatalf("settled %v, evidence %q, %v", changed, got, err)
				}
				changed, got, err = f.store.SettleWithRetry(ctx, a, k, token, result)
				if err != nil || changed || got != "" {
					t.Fatalf("replayed %v, evidence %q, %v", changed, got, err)
				}
				return nil
			})
			if got := f.state(); got.dirty != (tc.want == "") {
				t.Fatalf("unexpected publication state %+v", got)
			}
			if tc.want != "" {
				for range 3 {
					if err := f.runtime.publish(ctx); err != nil {
						t.Fatal(err)
					}
				}
				r := f.recording()
				words, ok := r["transcript_segments"].([]any)
				if !ok || r["v3_manual_end"] == true || r["record_transcription_empty"] != nil || len(words) != 1 {
					t.Fatal("lost provisional words or closed a recording")
				}
			}
		})
	}
}

// One owner's held Finish must not occupy a publication slot or block a
// later recording, even when the later recording is genuinely silent.
func TestNativeEmptyRetryDoesNotBlockNextFinish(t *testing.T) {
	ctx := t.Context()
	f := retryRecording(t)
	retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
		_, err := f.store.FailMeasuredGPU(ctx, a, k, token, 3, false, true)
		return err
	})
	retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
		_, err := f.store.Settle(ctx, a, k, token, session.Result{Paid: true})
		return err
	})
	const start = recordCapture + 120
	finish := f.finish
	finish.JobID = "second"
	finish.SealedAt = start + 60
	accept := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: []session.RecordRange{{Start: start, End: start + 60, Revision: 1}}, Finish: &finish})
	accept.Chunks[0].Capture = start
	accept.Chunks[0].Meta.ConversationID = "second"
	fields := f.recording()
	fields["id"], fields["finalization_job_id"], fields["record_sealed_at"] = "second", finish.JobID, finish.SealedAt
	fields["transcript_segments"] = []any{}
	fields["started_at"], fields["finished_at"] = time.Unix(start, 0).UTC(), time.Unix(start+6, 0).UTC()
	fields["v3_native_manual_stop"] = map[string]any{"job_id": finish.JobID, "revision": 1, "finished_at": fields["finished_at"]}
	doc := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("second")
	if _, err := doc.Set(ctx, fields); err != nil {
		t.Fatal(err)
	}
	if code := f.post(f.uid, accept); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settleRecord(true)
	if _, err := f.pool.Exec(ctx, "UPDATE sessions SET last_result_at=now()-interval '1 minute',dirty_since=now()-interval '1 minute' WHERE revision>flushed"); err != nil {
		t.Fatal(err)
	}
	for range 3 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	second, err := doc.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if second.Data()["v3_manual_end"] != true || f.recording()["v3_manual_end"] == true {
		t.Fatal("wrong recording ended")
	}
}

func TestNativeEmptyRetryKeepsSourceAndCountsOnce(t *testing.T) {
	ctx := t.Context()
	f := retryRecording(t)
	f.store.KeepStagedAudio = false
	gpu := &f.runtime.gpu
	gpu.emptyRetries = newEmptyRetries(prometheus.NewRegistry())
	bucket := &keptBucket{objects: map[string]string{}}
	server := httptest.NewServer(bucket)
	defer server.Close()
	client, err := gcs.NewService(ctx, option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	gpu.objects = batchobjects.SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "test", Codec: f.codec}
	retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
		return gpu.fail(ctx, a, k, token, false, new(4.0), &batch.SettlementReceipt{})
	})
	retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
		c, e := f.store.Lookup(ctx, a, k)
		if e != nil {
			return e
		}
		c.Object = session.ObjectRef{URI: handoverURI(f.uid, k), Generation: 7}
		raw := strings.TrimPrefix(c.Object.URI, "gs://fixture/")
		result := strings.TrimSuffix(raw, "audio") + "results/" + strings.Repeat("0", 32)
		bucket.put(raw, "source")
		bucket.put(result, "empty")
		wire := &batch.ResultReceipt{Object: batch.ObjectRef{URI: "gs://fixture/" + result, Generation: 7}}
		for range 2 {
			if e := gpu.commitGPU(ctx, a, c, token, wire, session.Result{}, &batch.SettlementReceipt{}); e != nil {
				return e
			}
		}
		if bucket.names() != raw {
			t.Fatal("expected only the source to remain")
		}
		return nil
	})
	checkSessionFailures(t, gpu.emptyRetries.WithLabelValues("gpu", "positive"), 1)
	checkSessionFailures(t, gpu.emptyRetries.WithLabelValues("gpu", "unknown"), 0)
}

func TestNativeEmptyRetryFirstMeasurement(t *testing.T) {
	for _, seconds := range []float64{0.1, 1.999, 2, 4} {
		t.Run(fmt.Sprint(seconds), func(t *testing.T) {
			f := retryRecording(t)
			f.store.KeepStagedAudio = true
			wire := &batch.ResultReceipt{Outcome: rules.NoRecoverableSpeech, SpeechSeconds: &seconds}
			raw := fmt.Appendf(nil, `{"audio_seconds":6,"speech_seconds":%g,"words":[]}`, seconds)
			result, err := speechResult(raw, 6, wire)
			if err != nil {
				t.Fatal(err)
			}
			retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
				c, e := f.store.Lookup(t.Context(), a, k)
				if e != nil {
					return e
				}
				return f.runtime.gpu.commitGPU(t.Context(), a, c, token, wire, result, &batch.SettlementReceipt{})
			})
			if f.state().dirty != (seconds < 2) {
				t.Fatalf("wrong publication decision for %g seconds", seconds)
			}
		})
	}
}
