package main

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Boundary traces start at a crash or a delayed delivery the ordinary upload
// generator cannot produce. Each reuses the same worker and store fixtures.
func TestRecordingModelEdges(t *testing.T) {
	t.Run("16", func(t *testing.T) {
		f, _ := loseDiscard(t, true)
		f.removeConversation("recording")
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND deleted_at IS NOT NULL") != 1 {
			t.Fatal("missing match treated as empty")
		}
	})
	t.Run("17", func(t *testing.T) {
		f, wire := loseDiscard(t, true)
		f.resend(wire)
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		f.leaveDeletion("recording", "tombstone")
		row := session.Session{ID: f.sid, UID: f.uid, Kind: session.ExternalUpload}
		if err := f.pool.QueryRow(t.Context(), "SELECT metadata->>'device_target',metadata->>'client_device_id' FROM session_chunks WHERE session_id=$1 LIMIT 1", f.sid).Scan(&row.DeviceTarget, &row.Metadata.ClientDeviceID); err != nil {
			t.Fatal(err)
		}
		f.scope(func(a queue.Admitting) error {
			_, err := f.runtime.writer.Recover(t.Context(), a, row)
			if lost, ok := errors.AsType[session.InitializationDeletionError](err); !ok || lost.ID != row.ID {
				return errors.Join(errors.New("missing match misclassified during recovery"), err)
			}
			return nil
		})
		f.expireInitialize()
		f.checkNeverRestored(false)
	})
	t.Run("18", func(t *testing.T) {
		q := finishedNotes(t, map[string]any{"summary_blocked_reason": "empty_output_exhausted", "summary_empty_failures": 3, "summary_due_at": nil, "v3_quiet_repair": true})
		q.publishTwice()
		doc := q.conversation(q.sid)
		if doc["summary_empty_rearms"] != int64(1) || doc["summary_blocked_reason"] != nil {
			t.Fatal("late words did not reopen exhausted notes once")
		}
		if doc["v3_quiet_repair"] != false {
			t.Fatal("new speech still marked quiet")
		}
	})
	t.Run("19", modelReleased)
	t.Run("20", modelInterruptedRead)
	t.Run("21", modelRescue)
	t.Run("26", modelFinishReplay)
	t.Run("22", func(t *testing.T) {
		f := openRecordFixture(t, nil)
		f.edit("recording", map[string]any{"recording": true, "record_audio_closed": true, "private_cloud_sync_enabled": true, "record_upload_revision": 1, "record_sealed_at": f.finish.SealedAt, "v3_manual_end_requested": true, "v3_finish_no_pointer_recording": true})
		if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges}); code != 200 {
			t.Fatal(code)
		}
		f.settleRecord(true)
		if _, err := f.pool.Exec(t.Context(), "UPDATE sessions SET last_result_at=now()-interval '1 minute',dirty_since=now()-interval '1 minute' WHERE revision>flushed"); err != nil {
			t.Fatal(err)
		}
		for range 3 {
			if err := f.runtime.publish(t.Context()); err != nil {
				t.Fatal(err)
			}
		}
		doc := f.recording()
		if doc["has_content"] != true || doc["v3_manual_end"] != true || doc["record_transcription_empty"] != nil {
			t.Fatal("empty answer changed live content or missed finish")
		}
	})
}

func modelReleased(t *testing.T) {
	f := openRecordFixture(t, nil)
	f.removeConversation("recording")
	ctx := t.Context()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Set(ctx, map[string]any{"data_protection_level": "standard", "private_cloud_sync_enabled": false}); err != nil {
		t.Fatal(err)
	}
	wire := recordAdmission(f.audio, sessionRecordWire{})
	wire.Chunks[0].Meta = session.Metadata{ClientDeviceID: "ios_01234567", Source: "omi", EngineEpoch: 1}
	if code := f.post(f.uid, wire); code != 200 {
		t.Fatal(code)
	}
	f.settle()
	var accepted time.Time
	if err := f.pool.QueryRow(ctx, `UPDATE session_chunks SET metadata=metadata||'{"v3":true}'::jsonb RETURNING received_at`).Scan(&accepted); err != nil {
		t.Fatal(err)
	}
	f.runtime.writer.Clock = clock.Fixed{T: accepted.Add(24*time.Hour + time.Second)}
	f.publishTwice()
	doc := f.conversation(f.sid)
	if doc["private_cloud_sync_enabled"] != false {
		t.Error("owner setting changed")
	}
	if doc["v3_held_audio_accepted_at"] != accepted.UTC() || doc["v3_released_words_landed_at"] == nil {
		t.Fatalf("release clock: accepted %v got %v", accepted, doc["v3_held_audio_accepted_at"])
	}
}

func modelInterruptedRead(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	f.scope(func(a queue.Admitting) error {
		return f.runtime.writer.Docs.Fenced(ctx, a, f.uid, func(tx *docstore.Tx) error {
			for i := range 301 {
				ref, err := docstore.Doc("users", f.uid, "deleted_conversations", fmt.Sprint(i))
				if err != nil {
					return err
				}
				if err := tx.Set(ref, map[string]any{"created_at": time.Unix(4000, 0), "started_at": time.Unix(3999, 0), "deleted_at": time.Unix(4100, 0)}); err != nil {
					return err
				}
			}
			return nil
		})
	})
	w := f.runtime.writer
	w.Clock = clock.Fixed{T: time.Unix(200, 0)}
	w.Count = func(_, op string, n int) {
		if op == "read" && n == 300 {
			cancel()
		}
	}
	row := session.Session{UID: f.uid, ID: "upload", Kind: session.ExternalUpload, CaptureStart: 100, CaptureEnd: 101, Revision: 1, DeviceUnsavedSince: time.Unix(150, 0)}
	f.scope(func(a queue.Admitting) error {
		_, err := w.Initialize(ctx, a, row)
		if ctx.Err() == nil || err == nil || errors.Is(err, session.ErrInitializeRefused) {
			t.Fatalf("interrupted page lost its retry class: %v", err)
		}
		_, err = w.Initialize(t.Context(), a, row)
		return err
	})
}

func modelRescue(t *testing.T) {
	f, wire := closedUpload(t, false)
	f.edit("recording", map[string]any{"record_audio_closed": false})

	if code := f.post(f.uid, wire); code != 200 {
		t.Fatal(code)
	}
	f.settle()
	if _, err := f.pool.Exec(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"recovered","v3":true}'::jsonb`); err != nil {
		t.Fatal(err)
	}
	f.publishTwice()
	if f.ops["flush/rescue_left_out"] != 1 {
		t.Fatal("unexpected rescue placement without a finished card")
	}
}

func modelFinishReplay(t *testing.T) {
	f := openRecordFixture(t, nil)
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != 200 {
		t.Fatal(code)
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	f.scope(func(a queue.Admitting) error {
		for _, first := range []bool{true, false} {
			changed, err := f.store.RecordFinished(t.Context(), a, f.sid, f.finish)
			if err != nil {
				return err
			}
			if changed != first {
				return errors.New("finish replay")
			}
		}
		return nil
	})
	if !f.state().finished {
		t.Fatal("finish not durable")
	}
}
