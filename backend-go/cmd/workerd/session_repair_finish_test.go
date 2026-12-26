package main

import (
	"context"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func legacySilence(t *testing.T, zero, stop bool) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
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
	for name, fields := range map[string]map[string]any{
		"deleted": {"deleted": true}, "locked": {"is_locked": true}, "new seal": {"record_upload_revision": 2}, "open": {"record_audio_closed": false}, "cancelled": {"v3_manual_end_requested": false}, "private": {"private_cloud_sync_enabled": false},
	} {
		t.Run(name, func(t *testing.T) {
			f := legacySilence(t, true, false)
			f.edit("recording", fields)
			if err := f.runtime.repairFinishes(t.Context()); err != nil {
				t.Fatal(err)
			}
			if f.recording()["v3_manual_end"] == true {
				t.Fatal("unsafe Finish")
			}
		})
	}
}
