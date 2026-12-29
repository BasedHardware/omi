package main

import (
	"context"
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
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func retryRecording(t *testing.T) *recordFixture {
	t.Helper()
	return retryPartFixture(t, true)
}

func retryPartFixture(t *testing.T, finish bool) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.store.SecondTranscriber = true
	f.edit("recording", map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true, "finalization_job_id": f.finish.JobID, "finalization_revision": 1,
		"v3_native_manual_stop": map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": time.Unix(recordCapture+6, 0).UTC()}})
	wire := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges}
	if finish {
		wire.Finish = &f.finish
	}
	if code := f.admit(wire); code != http.StatusOK {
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

func checkNativeCoverage(t *testing.T, f *recordFixture) {
	t.Helper()
	f.scope(func(a queue.Admitting) error {
		window := sessionstore.PieceWindow{Conversation: "recording", Start: recordCapture, End: recordCapture + 60}
		pieces, ok, err := f.store.Pieces(t.Context(), a, window, 10, func(session.Chunk) bool { return true })
		if err != nil || !ok || len(pieces) != 1 || pieces[0].State != sessionstore.PieceUnknown {
			t.Fatalf("native coverage = %v, complete=%t, error=%v", pieces, ok, err)
		}
		return nil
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
		{name: "deferred speech", prior: []float64{4}, deferGPU: true, want: "positive"},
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
					state, err := f.store.FailMeasuredGPU(ctx, a, k, token, 3, false, &seconds)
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
				result := session.Result{Paid: true, GPUHeard: tc.current, SilenceProved: !tc.current}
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
			var silent bool
			if err := f.pool.QueryRow(ctx, `SELECT COALESCE(metadata->'no_speech'='true'::jsonb,false)
				FROM session_chunks WHERE uid=$1 AND session_id=$2`, f.uid, f.sid).Scan(&silent); err != nil {
				t.Fatal(err)
			}
			if silent != (tc.want == "") {
				t.Fatalf("no_speech=%t for evidence %q", silent, tc.want)
			}
			checkNativeCoverage(t, f)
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
		_, err := f.store.FailMeasuredGPU(ctx, a, k, token, 3, false, new(4.0))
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
			publishRetryParts(t, f)
			if ended := f.recording()["v3_manual_end"] == true; ended != (seconds < 2) {
				t.Fatal("wrong first Finish")
			}
		})
	}
}

func publishRetryParts(t *testing.T, f *recordFixture) {
	t.Helper()
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, "UPDATE sessions SET last_result_at=now()-interval '2 minutes',dirty_since=now()-interval '2 minutes' WHERE dirty_since IS NOT NULL"); err != nil {
		t.Fatal(err)
	}
	for range 3 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
		if err := f.runtime.promote(ctx); err != nil {
			t.Fatal(err)
		}
	}
}

func TestNativeEmptyRetryKeepsSiblingsTogether(t *testing.T) {
	for _, mode := range []string{"retry", "deferred", "terminal", "first", "words first"} {
		t.Run(mode, func(t *testing.T) {
			ctx := t.Context()
			f := retryPartFixture(t, mode != "words first")
			f.edit("recording", map[string]any{"finished_at": time.Unix(recordCapture+15, 0).UTC(), "v3_native_manual_stop": map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": time.Unix(recordCapture+15, 0).UTC()}})
			words := func() {
				retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
					raw := []byte(`{"audio_seconds":6,"speech_seconds":2,"words":[{"word":"More words.","timestamp":[1,3]}],"diarization":{"turns":[{"start":1,"end":3,"speaker":"SPEAKER_02"}]}}`)
					_, err := f.store.Settle(ctx, a, k, token, session.Result{Paid: true, Payload: raw, SpeechSeconds: 2})
					return err
				})
			}
			empty := func() { settleEmptyPart(t, f, mode) }
			first, second := empty, words
			if mode == "words first" {
				first, second = words, empty
			}
			first()
			sid := f.sid
			publishRetryParts(t, f)
			later := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish})
			later.Chunks[0].Capture = recordCapture + 9
			if code := f.post(f.uid, later); code != http.StatusOK {
				t.Fatal(code)
			}
			second()
			if f.sid != sid {
				t.Fatal("publication split a recording")
			}
			publishRetryParts(t, f)
			r := f.recording()
			if r["v3_manual_end"] == true || r["record_transcription_empty"] != nil || f.state().finished {
				t.Fatal("ended without the held part")
			}
			if !strings.Contains(strings.Join(f.transcript(), " "), "More words.") {
				t.Fatal("lost other part")
			}
		})
	}
}

func settleEmptyPart(t *testing.T, f *recordFixture, mode string) {
	t.Helper()
	ctx := t.Context()
	fail := func(seconds float64) {
		retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
			return f.runtime.gpu.fail(ctx, a, k, token, false, &seconds, &batch.SettlementReceipt{})
		})
	}
	switch mode {
	case "terminal":
		fail(4)
		fail(0)
		fail(0)
		var count int
		err := f.pool.QueryRow(ctx, `SELECT count(*) FROM session_chunks WHERE attempts=3 AND state='complete' AND result IS NULL AND result_revision IS NULL
 AND metadata->'gpu_two_seconds_generation'=to_jsonb(object_generation)
 AND metadata->'gpu_terminal_empty_generation'=to_jsonb(object_generation)`).Scan(&count)
		if err != nil || count != 1 {
			t.Fatal("terminal evidence", count, err)
		}
		return
	case "deferred":
		deferEmptyPart(t, f)
	case "first":
	default:
		fail(4)
	}
	retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
		_, evidence, err := f.store.SettleWithRetry(ctx, a, k, token, session.Result{Paid: true, GPUHeard: mode == "first"})
		if mode == "deferred" && evidence != "unknown" {
			t.Fatalf("deferred evidence %q", evidence)
		}
		return err
	})
}

func deferEmptyPart(t *testing.T, f *recordFixture) {
	t.Helper()
	var id batchIdentityWire
	retryGPU(t, f, func(_ queue.Admitting, k session.IdempotencyKey, token string) error {
		job, err := batch.NewJob(batch.Job{Kind: batch.KindComputeFresh, OwnerID: f.uid, Epoch: 1, SegmentID: string(k)})
		if err != nil {
			return err
		}
		id = batchIdentityWire{f.uid, 1, string(k), job.Key, token}
		return nil
	})
	endpoint := batchComputeEndpoint{compute: &f.runtime.gpu, caller: func(context.Context, string) int { return http.StatusOK }}
	body := computeJSON(t, batchDeferWire{batchHeartbeatWire: batchHeartbeatWire{batchWireVersion{1}, id}, RetryAfter: 30, Refused: true})
	got := computeRequest(t, endpoint.routes(), "defer", body, "token")
	if got.Code != http.StatusOK || !strings.Contains(got.Body.String(), `"changed":true`) {
		t.Fatalf("defer %d %s", got.Code, got.Body)
	}
}

func TestNativeEmptyRetryOldTerminalReport(t *testing.T) {
	f := retryRecording(t)
	settleEmptyPart(t, f, "terminal")
	// Helm 60 left a completed part with no result revision and no marker.
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, `UPDATE sessions SET revision=0,flushed=0;
 UPDATE session_chunks SET metadata=metadata-'gpu_terminal_empty_generation'-'gpu_two_seconds_generation'-'gpu_heard_generation'`); err != nil {
		t.Fatal(err)
	}
	publishRetryParts(t, f)
	var kept bool
	err := f.pool.QueryRow(ctx, `SELECT empty_at IS NULL AND revision=flushed AND revision>0 AND dirty_since IS NULL FROM sessions`).Scan(&kept)
	if err != nil || !kept || f.recording()["v3_manual_end"] == true {
		t.Fatal("lost previous worker's unresolved part", err)
	}
}
