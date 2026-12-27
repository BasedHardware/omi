package main

import (
	"context"
	"fmt"
	"maps"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func legacySilence(t *testing.T, zero, stop bool) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.store.FinishUnavailable = true
	fields := map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true, "transcript_segments": []any{}}
	wire := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges}
	if stop {
		wire.Finish = &f.finish
		fields["finalization_job_id"], fields["finalization_revision"] = f.finish.JobID, 1
		fields["v3_native_manual_stop"] = map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": time.Unix(recordCapture+6, 0).UTC()}
	} else {
		fields["v3_finish_no_pointer_recording"] = true
	}
	f.edit("recording", fields)
	if code := f.admit(wire); code != 200 {
		t.Fatal(code)
	}
	f.settleRecord(true)
	sql := "UPDATE sessions SET flushed=revision,dirty_since=NULL"
	if zero {
		sql = "UPDATE session_chunks SET result_revision=NULL; UPDATE sessions SET revision=0,flushed=0,dirty_since=NULL,empty_at=now(),conversation_id=NULL"
	}
	if _, err := f.pool.Exec(t.Context(), sql); err != nil {
		t.Fatal(err)
	}
	return f
}

func TestFinishRepairAcrossReplicas(t *testing.T) {
	for _, tc := range []struct {
		name       string
		zero, stop bool
	}{
		{"closed", true, false}, {"flushed", false, false}, {"closed stop", true, true}, {"flushed stop", false, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := legacySilence(t, tc.zero, tc.stop)
			var wakes atomic.Int32
			f.runtime.records.writer.WakeV3 = func(context.Context, queue.Admitting, session.Session) { wakes.Add(1) }
			f.runtime.records.writer.Count = nil
			second := &sessionRuntime{store: f.store, privacy: f.privacy, gpu: f.runtime.gpu, records: f.runtime.records}
			errs := make(chan error, 2)
			for _, pod := range []*sessionRuntime{f.runtime, second} {
				go func() { errs <- pod.repairFinishes(t.Context()) }()
			}
			for range 2 {
				if err := <-errs; err != nil {
					t.Fatal(err)
				}
			}
			for range 3 {
				if err := second.repairFinishes(t.Context()); err != nil {
					t.Fatal(err)
				}
			}
			row := f.recording()
			if row["v3_manual_end"] != true || row["record_transcription_empty"] == nil || row["record_projection_revision"] != int64(1) || wakes.Load() != 0 {
				t.Fatalf("finish %v projection %v wakes %d", row["v3_manual_end"], row["record_projection_revision"], wakes.Load())
			}
			var paid, rev, flushed, result int
			if err := f.pool.QueryRow(t.Context(), "SELECT paid_calls,revision,flushed,result_revision FROM sessions JOIN session_chunks USING(uid,session_id) JOIN owner_usage USING(uid)").Scan(&paid, &rev, &flushed, &result); err != nil {
				t.Fatal(err)
			}
			if paid != 1 || rev != 1 || flushed != 1 || result != 1 {
				t.Fatalf("paid %d revision %d flushed %d result %d", paid, rev, flushed, result)
			}
		})
	}
}

func TestFinishRepairHonorsFences(t *testing.T) {
	// Every refused attempt leaves the SQL state untouched. Restore the
	// original document and cursor so each fence sees the same session.
	f := legacySilence(t, true, false)
	original := f.recording()
	for name, fields := range map[string]map[string]any{
		"no seal": {"record_sealed_at": nil}, "zero seal": {"record_sealed_at": 0}, "notes": {"summary_completed_at": "x"}, "merged": {"sync_merged_into": "o"}, "discarded": {"discarded": true},
		"uploads open": {"record_upload_sessions": map[string]any{"a": 1}}, "failed": {"record_upload_failed": true}, "retained": {"retained_without_transcription_at": 5.0},
		"deleted": {"deleted": true}, "locked": {"is_locked": true}, "new seal": {"record_upload_revision": 2}, "open": {"record_audio_closed": false}, "cancelled": {"v3_manual_end_requested": false}, "private": {"private_cloud_sync_enabled": false},
	} {
		t.Run(name, func(t *testing.T) {
			doc := maps.Clone(original)
			maps.Copy(doc, fields)
			f.setConversation("recording", doc)
			f.runtime.finishCursor = sessionstore.FinishCursor{}
			if err := f.runtime.repairFinishes(t.Context()); err != nil {
				t.Fatal(err)
			}
			if f.recording()["v3_manual_end"] == true {
				t.Fatal("unsafe Finish")
			}
		})
	}
}

func TestFinishRepairShownWords(t *testing.T) {
	for _, stop := range []bool{false, true} {
		for _, zero := range []bool{false, true} {
			t.Run(fmt.Sprintf("stop=%t/zero=%t", stop, zero), func(t *testing.T) {
				f := legacySilence(t, zero, stop)
				seg := []any{map[string]any{"id": "p", "text": "live words", "start": 1.5, "end": 4.5, "speaker": "SPEAKER_00", "speaker_id": int64(0), "is_user": false}}
				f.edit("recording", map[string]any{"transcript_segments": seg, "has_content": true})

				text := f.rawTranscript()
				for range 3 {
					if err := f.runtime.repairFinishes(t.Context()); err != nil {
						t.Fatal(err)
					}
				}
				m := f.recording()
				if m["v3_manual_end"] != true || m["record_transcription_empty"] != nil || m["v3_manual_finish_empty"] == true || f.rawTranscript() != text || f.count("SELECT paid_calls FROM owner_usage") != 1 {
					t.Fatalf("end %v revision %v", m["v3_manual_end"], m["record_projection_revision"])
				}
			})
		}
	}
}

func TestFinishRepairReachesTailAfterRestart(t *testing.T) {
	f := legacySilence(t, true, false)
	for i := range 40 {
		if _, err := f.pool.Exec(t.Context(), "INSERT INTO queue_tenants(uid) VALUES ($1)", fmt.Sprintf("a%03d", i)); err != nil {
			t.Fatal(err)
		}
		if _, err := f.pool.Exec(t.Context(), "INSERT INTO owner_usage(uid) VALUES ($1)", fmt.Sprintf("a%03d", i)); err != nil {
			t.Fatal(err)
		}
		if _, err := f.pool.Exec(t.Context(), "INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,'c',false)", fmt.Sprintf("a%03d", i)); err != nil {
			t.Fatal(err)
		}
	}
	for range 10 { // ten restarts, four passes each
		pod := &sessionRuntime{finishCursor: initialFinishCursor(), store: f.store, privacy: f.privacy, gpu: f.runtime.gpu, records: f.runtime.records}
		for range 4 {
			if err := pod.repairFinishes(t.Context()); err != nil {
				t.Fatal(err)
			}
		}
	}
	if f.recording()["v3_manual_end"] != true {
		t.Fatal("missed recording after restart")
	}
}

// Two parts: words published by the old worker, silence settled without a revision.
func TestFinishRepairMixed(t *testing.T) {
	f := openRecordFixture(t, nil)
	f.store.FinishUnavailable = true
	f.edit("recording", map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt,
		"v3_manual_end_requested": true, "v3_finish_no_pointer_recording": true, "has_content": true, "record_projection_revision": 1, "sync_batch_session_revision": 1})
	wire := recordAdmission(f.audio, sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges})
	c := wire.Chunks[0]
	c.Capture += 6
	wire.Chunks = append(wire.Chunks, c)
	if code := f.post(f.uid, wire); code != 200 {
		t.Fatal(code)
	}
	f.settleRecord(false)
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET result=NULL,speech_seconds=0,result_revision=NULL WHERE capture_start_s=(SELECT max(capture_start_s) FROM session_chunks); UPDATE sessions SET revision=1,flushed=1,dirty_since=NULL,conversation_id=target_conversation_id"); err != nil {
		t.Fatal(err)
	}
	text := f.rawTranscript()
	for range 3 {
		if err := f.runtime.repairFinishes(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	if f.recording()["v3_manual_end"] != true || f.rawTranscript() != text || f.count("SELECT count(*) FROM session_chunks WHERE result_revision IS NULL") != 0 || f.count("SELECT paid_calls FROM owner_usage") != 2 {
		t.Fatalf("end %v paid %d", f.recording()["v3_manual_end"], f.count("SELECT paid_calls FROM owner_usage"))
	}
}
