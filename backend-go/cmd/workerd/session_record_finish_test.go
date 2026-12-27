package main

import (
	"context"
	"encoding/json"
	"maps"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSealedRecordingPublishesFinish(t *testing.T) {
	for _, tc := range []struct {
		name                        string
		silent, stop, window, plain bool
		shown                       bool // Live words are on the card before the results land.
	}{
		{name: "empty answer keeps shown words", silent: true, shown: true},
		{name: "silent stop", silent: true, stop: true}, {name: "spoken stop", stop: true},
		{name: "silent request", silent: true}, {name: "spoken request"}, {name: "plain request", plain: true}, {name: "silent window", silent: true, window: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			wakes := 0
			f.runtime.records.writer.WakeV3 = func(context.Context, queue.Admitting, session.Session) { wakes++ }
			conversations := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
			end := time.Unix(recordCapture+6, 0).UTC()
			fields := map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true}
			wire := sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges}
			switch {
			case tc.stop:
				wire.Finish = &f.finish
				fields["finalization_job_id"], fields["finalization_revision"] = f.finish.JobID, 1
				fields["v3_native_manual_stop"] = map[string]any{"job_id": f.finish.JobID, "revision": 1, "finished_at": end}
			case tc.window:
				fields["v3_finish_no_pointer_window_id"] = "live"
				if _, err := conversations.Doc("live").Set(ctx, map[string]any{"v3_derived": true, "status": "in_progress", "tile_state": "live", "finished_at": end, "v3_recording_ids": []string{"recording"}}); err != nil {
					t.Fatal(err)
				}
			case !tc.plain:
				fields["v3_finish_no_pointer_recording"] = true
			}
			stored := f.recording()
			if tc.silent && !tc.shown {
				stored["transcript_segments"] = []any{}
			}
			maps.Copy(stored, fields)
			if _, err := conversations.Doc("recording").Set(ctx, stored); err != nil {
				t.Fatal(err)
			}
			if code := f.admit(wire); code != http.StatusOK {
				t.Fatal(code)
			}
			f.settleRecord(tc.silent)
			if _, err := f.pool.Exec(ctx, "UPDATE sessions SET last_result_at=now()-interval '1 minute',dirty_since=now()-interval '1 minute' WHERE revision>flushed"); err != nil {
				t.Fatal(err)
			}
			for range 3 {
				if err := f.runtime.publish(ctx); err != nil {
					t.Fatal(err)
				}
			}
			t.Logf("publication operations %v, accounted reads %d", f.ops, f.traceR.Load())
			// Lose the SQL receipt of the committed write.
			if _, err := f.pool.Exec(ctx, "UPDATE sessions SET flushed=0,dirty_since=now()-interval '1 minute'"); err != nil {
				t.Fatal(err)
			}
			if err := f.runtime.publish(ctx); err != nil {
				t.Fatal(err)
			}
			if wakes != 1 {
				t.Fatalf("builder wakes %d", wakes)
			}
			row := f.recording()
			if row["v3_manual_end"] != true || row["v3_pending"] != true || row["v3_pending_since"] == nil || f.ops["record/write"] != 1 {
				t.Fatal("missing one committed Finish")
			}
			if tc.stop && (row["v3_native_manual_ready_revision"] != int64(1) || row["v3_native_manual_ready_proof"] == nil) {
				t.Fatal("missing stop proof")
			}
			if (row["v3_manual_finish_empty"] == true) != (tc.silent && !tc.stop && !tc.shown) {
				t.Fatal("wrong empty marker")
			}
			if row["has_content"] != (!tc.silent || tc.shown) || (row["record_transcription_empty"] != nil) != (tc.silent && !tc.shown) {
				t.Fatalf("content %v, empty receipt %v", row["has_content"], row["record_transcription_empty"])
			}
			if words, ok := row["transcript_segments"].([]any); tc.shown && (!ok || len(words) != 1) {
				t.Fatal("an empty answer erased words already shown")
			}
		})
	}
}

// batchWords is the transcript every settled piece gets.
func batchWords(t *testing.T) []byte {
	t.Helper()
	raw, err := json.Marshal(map[string]any{
		"audio_seconds": 6, "speech_seconds": 3.5,
		"words":       []map[string]any{{"word": "Batch words.", "timestamp": []float64{1.25, 4.75}}},
		"diarization": map[string]any{"turns": []map[string]any{{"start": 1, "end": 5, "speaker": "SPEAKER_02"}}},
	})
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func (f *recordFixture) settleRecord(silent bool) {
	f.t.Helper()
	ctx := f.t.Context()
	leases, err := f.store.Claim(ctx, session.GPU, 4, 400, time.Minute)
	if err != nil || len(leases) == 0 {
		f.t.Fatalf("claim: %+v %v", leases, err)
	}
	raw := batchWords(f.t)
	f.scope(func(a queue.Admitting) error {
		for _, held := range leases {
			if granted, err := f.store.Authorize(ctx, a, held.Chunk.Key, held.Reservation()); err != nil || !granted {
				f.t.Fatalf("grant: %v %v", granted, err)
			}
			result := session.Result{Payload: raw, SpeechSeconds: 3.5, Paid: true}
			if silent {
				result = session.Result{Paid: true}
			}
			if _, err := f.store.Settle(ctx, a, held.Chunk.Key, held.Reservation(), result); err != nil {
				return err
			}
			f.sid = held.Chunk.SessionID
		}
		return nil
	})
}
