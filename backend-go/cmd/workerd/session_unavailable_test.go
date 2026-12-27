package main

import (
	"context"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type checkFinishCopies func([]session.Chunk) ([]bool, error)

func (fn checkFinishCopies) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	return fn(chunks)
}

func pendingFinish(t *testing.T, terminal bool) *recordFixture {
	t.Helper()
	ctx := t.Context()
	f := retryRecording(t)
	f.store.KeepStagedAudio = true
	f.edit("recording", map[string]any{"transcript_segments": []any{}, "status": "completed", "has_content": false, "v3_finish_requested": map[string]any{"at": time.Now().UTC().Add(-25 * time.Hour), "path": "finalization_job"}})
	if terminal {
		for range 3 {
			retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
				seconds := 0.0
				return f.runtime.gpu.fail(ctx, a, k, token, false, &seconds, &batch.SettlementReceipt{})
			})
		}
	} else {
		retryGPU(t, f, func(a queue.Admitting, k session.IdempotencyKey, token string) error {
			_, _, err := f.store.SettleWithRetry(ctx, a, k, token, session.Result{Paid: true, GPUHeard: true})
			return err
		})
	}
	publishRetryParts(t, f)
	if _, err := f.pool.Exec(ctx, "UPDATE session_chunks SET settled_at=now()-interval '25 hours'"); err != nil {
		t.Fatal(err)
	}
	f.runtime.purger.gate = eraseGate(f.db.Store)
	return f
}

func finishLap(t *testing.T, f *recordFixture) {
	t.Helper()
	f.runtime.finishCursor = sessionstore.FinishCursor{}
	if err := f.runtime.repairFinishes(t.Context()); err != nil {
		t.Fatal(err)
	}
}

func TestUnavailableFinish(t *testing.T) {
	for _, terminal := range []bool{false, true} {
		t.Run(map[bool]string{false: "heard", true: "three failed attempts"}[terminal], func(t *testing.T) {
			f := pendingFinish(t, terminal)
			finishLap(t, f)
			if f.recording()["v3_transcript_unavailable"] != nil {
				t.Fatal("notice with writer off")
			}
			calls := 0
			f.runtime.finishCopies = checkFinishCopies(func(chunks []session.Chunk) ([]bool, error) {
				calls++
				if len(chunks) != 1 || chunks[0].Object.Generation < 1 {
					t.Fatal("missing source")
				}
				return []bool{true}, nil
			})
			finishLap(t, f)
			publishRetryParts(t, f)
			finishLap(t, f)
			m := f.recording()
			if calls != 1 || m["v3_transcript_unavailable"] != true || m["v3_transcript_unavailable_revision"] != int64(1) || m["v3_pending"] != true || m["v3_manual_end"] != nil || m["record_transcription_empty"] != nil || m["summary_completed_at"] != nil {
				t.Fatalf("checks=%d, notice=%v, revision=%v, ended=%v", calls, m["v3_transcript_unavailable"], m["v3_transcript_unavailable_revision"], m["v3_manual_end"])
			}
			if f.count("SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL AND result_revision IS NULL AND staging_purge_at IS NULL AND state='complete'") != 1 {
				t.Fatal("lost source")
			}
		})
	}
}

func TestUnavailableDeletionWins(t *testing.T) {
	f := pendingFinish(t, true)
	calls := 0
	f.runtime.finishCopies = checkFinishCopies(func(_ []session.Chunk) ([]bool, error) {
		calls++
		_, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc("recording").Set(t.Context(), map[string]any{"deleted": true})
		return []bool{true}, err
	})
	finishLap(t, f)
	if calls != 1 || f.recording()["v3_transcript_unavailable"] != nil {
		t.Fatal("lost deletion race", calls)
	}
}

func TestUnavailableLateWords(t *testing.T) {
	t.Run("original", func(t *testing.T) { lateNoticeWords(t, false) })
	t.Run("resealed", func(t *testing.T) { lateNoticeWords(t, true) })
}

func lateNoticeWords(t *testing.T, reseal bool) {
	t.Helper()
	f := pendingFinish(t, true)
	end := time.Unix(recordCapture+15, 0).UTC()
	f.edit("recording", map[string]any{"finished_at": end, "v3_native_manual_stop": map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": end}})
	f.runtime.finishCopies = everyCopy{}
	finishLap(t, f)
	if f.recording()["v3_transcript_unavailable"] != true {
		t.Fatal("notice missing")
	}
	if reseal {
		f.edit("recording", map[string]any{"record_upload_revision": 2})
		f.ranges[0].Revision = 2
		f.finish.UploadRevision = 2
	}
	later := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish})
	later.Chunks[0].Capture = recordCapture + 9
	if code := f.post(f.uid, later); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	publishRetryParts(t, f)
	finishLap(t, f)
	m := f.recording()
	if !strings.Contains(strings.Join(f.transcript(), " "), "Batch words.") || m["v3_transcript_unavailable"] != nil || m["v3_transcript_unavailable_revision"] != nil || m["v3_pending"] != true {
		t.Fatalf("late words=%v marker=%v pending=%v", f.transcript(), m["v3_transcript_unavailable"], m["v3_pending"])
	}
}

func TestUnavailableStillWaiting(t *testing.T) {
	for _, mode := range []string{"recent", "missing timestamp", "disabled cloud", "already has words", "hold", "new seal", "privacy", "lost copy check", "owner delete", "changed copy"} {
		t.Run(mode, func(t *testing.T) {
			f := pendingFinish(t, true)
			ctx := t.Context()
			sql := func(q string) {
				t.Helper()
				if _, err := f.pool.Exec(ctx, q); err != nil {
					t.Fatal(err)
				}
			}
			switch mode {
			case "recent":
				sql("UPDATE session_chunks SET settled_at=now()")
			case "missing timestamp":
				f.edit("recording", map[string]any{"v3_finish_requested": nil})
			case "disabled cloud":
				f.edit("recording", map[string]any{"private_cloud_sync_enabled": false})
			case "already has words":
				f.edit("recording", map[string]any{"has_content": true, "transcript_segments": []any{map[string]any{"text": "keep"}}})
			}
			calls := 0
			f.runtime.finishCopies = checkFinishCopies(func([]session.Chunk) ([]bool, error) {
				calls++
				switch mode {
				case "hold":
					if _, err := f.db.Raw.Collection("legal_holds").Doc(f.uid).Set(ctx, map[string]any{"active": true, "issuer": "admin", "schema_version": "legal_hold.v1"}); err != nil {
						t.Fatal(err)
					}
				case "new seal":
					f.edit("recording", map[string]any{"record_upload_revision": 2})
				case "privacy":
					sql("INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('record-owner','recording')")
				case "lost copy check":
					return nil, context.DeadlineExceeded
				case "owner delete":
					f.edit("recording", map[string]any{"deleted": true})
				case "changed copy":
					sql("UPDATE session_chunks SET object_generation=object_generation+1")
				}
				return []bool{true}, nil
			})
			f.runtime.finishCursor = sessionstore.FinishCursor{}
			err := f.runtime.repairFinishes(ctx)
			if f.recording()["v3_transcript_unavailable"] != nil {
				t.Fatal("notice issued", mode)
			}
			switch mode {
			case "recent", "missing timestamp", "disabled cloud", "already has words":
				if calls != 0 || err != nil {
					t.Fatal("unexpected lookup", calls, err)
				}
			default:
				if calls != 1 {
					t.Fatal("missed the race", calls, err)
				}
			}
		})
	}
}

func TestUnavailableBackoff(t *testing.T) {
	f := pendingFinish(t, true)
	f.runtime.finishChecks = newFinishChecks(prometheus.NewRegistry())
	calls := 0
	f.runtime.finishCopies = checkFinishCopies(func(_ []session.Chunk) ([]bool, error) {
		calls++
		if calls <= 3 {
			return nil, context.DeadlineExceeded
		}
		return []bool{true}, nil
	})
	for range 3 {
		f.runtime.finishCursor = sessionstore.FinishCursor{}
		if err := f.runtime.repairFinishes(t.Context()); err == nil {
			t.Fatal("expected lookup failure")
		}
	}
	finishLap(t, f)
	if calls != 3 || f.recording()["v3_transcript_unavailable"] != nil {
		t.Fatal("retry was not delayed", calls)
	}
	check, ok := f.recording()["v3_finish_copy_check"].(map[string]any)
	if !ok {
		t.Fatal("missing inspection record")
	}
	check["retry_at"] = time.Now().UTC().Add(-time.Minute)
	f.edit("recording", map[string]any{"v3_finish_copy_check": check})
	finishLap(t, f)
	if calls != 4 || f.recording()["v3_transcript_unavailable"] != true {
		t.Fatal("healthy retry did not issue notice", calls)
	}
	for outcome, n := range map[string]float64{"error": 2, "backoff": 1, "copies_present": 1, "copy_missing": 0} {
		checkSessionFailures(t, f.runtime.finishChecks.WithLabelValues(outcome), n)
	}
}

func TestUnavailableSupersededBySilentFinish(t *testing.T) {
	f := legacySilence(t, false, true)
	f.edit("recording", map[string]any{"v3_transcript_unavailable": true, "v3_transcript_unavailable_revision": 1})
	finishLap(t, f)
	row := f.recording()
	if row["v3_manual_end"] != true || row["record_transcription_empty"] == nil || row["v3_transcript_unavailable"] != nil || row["v3_transcript_unavailable_revision"] != nil {
		t.Fatal("confirmed silence did not retire notice")
	}
}
