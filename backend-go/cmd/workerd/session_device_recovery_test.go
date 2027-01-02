package main

import (
	"context"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestNamedDeletionBeforeFirstInitialize(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrInitializeRefused) ||
		f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL AND deleted_at IS NULL") != 1 ||
		f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 {
		t.Fatalf("absence alone must allow retry: %v", err)
	}
	f.writeTombstone("recording")
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	f.checkPurged("recording")
}

func openDeviceUpload(t *testing.T) (*recordFixture, sessionAdmissionWire) {
	t.Helper()
	f, wire := closedUpload(t, false)
	data := f.recording()
	data["record_audio_closed"] = false
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	return f, wire
}

func lostDeviceBinding(t *testing.T) (*recordFixture, sessionAdmissionWire) {
	t.Helper()
	f, wire := openDeviceUpload(t)
	if err := f.publishExternal(lostInitialize{f.runtime.writer, func() {}}); !errors.Is(err, context.DeadlineExceeded) ||
		f.recording()["sync_batch_session_id"] != f.sid {
		t.Fatalf("expected a committed device match: %v", err)
	}
	return f, wire
}

func TestDeviceDeletionAfterLostInitialize(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"soft", "hard", "finished notice", "notice only"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			f, wire := lostDeviceBinding(t)
			ctx := t.Context()
			user := f.db.Raw.Collection("users").Doc(f.uid)
			ref := user.Collection("conversations").Doc("recording")
			if mode == "soft" {
				data := f.recording()
				data["deleted"] = true
				if _, err := ref.Set(ctx, data); err != nil {
					t.Fatal(err)
				}
			} else {
				if _, err := ref.Delete(ctx); err != nil {
					t.Fatal(err)
				}
				f.writeTombstone("unrelated")
				if _, err := f.db.Raw.Collection("users").Doc("another").Collection("deleted_conversations").Doc("recording").Set(ctx, map[string]any{"deleted": true}); err != nil {
					t.Fatal(err)
				}
				if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) ||
					f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 ||
					f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
					t.Fatalf("missing document or unrelated deletion caused purge: %v", err)
				}
				if mode != "notice only" {
					f.writeTombstone("recording")
				}
			}
			if mode == "finished notice" || mode == "notice only" {
				if err := f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
					t.Fatal(err)
				}
				for range 2 {
					if err := f.purgePass(); err != nil {
						t.Fatal(err)
					}
				}
				if f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NOT NULL") != 1 {
					t.Fatal("native purge did not finish")
				}
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			var finished bool
			if err := f.pool.QueryRow(ctx, `SELECT finished_at IS NOT NULL AND NOT inferred FROM session_privacy_purges
				WHERE uid=$1 AND conversation_id=$2`, f.uid, f.sid).Scan(&finished); err != nil || !finished {
				t.Fatalf("session purge did not finish: %v", err)
			}
			if f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 ||
				f.db.Exists(t, "users/"+f.uid+"/sync_device_bindings/"+f.sid) {
				t.Fatal("incomplete session purge")
			}
			if code := f.post(f.uid, wire); code != http.StatusGone {
				t.Fatalf("replay: %d", code)
			}
			if drained, err := f.store.SealEpoch(ctx, f.uid, 1<<40); err != nil || !drained {
				t.Fatalf("epoch blocked: %v", err)
			}
		})
	}
}

func TestRecoveredDeviceBindingRetiredOnFlush(t *testing.T) {
	t.Parallel()
	f, _ := lostDeviceBinding(t)
	path := "users/" + f.uid + "/sync_device_bindings/" + f.sid
	if err := f.publishExternal(f.runtime.writer); err != nil || !f.db.Exists(t, path) ||
		f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND live") != 1 {
		t.Fatalf("device binding not recovered: %v", err)
	}
	if err := f.publishExternal(f.runtime.writer); err != nil || f.db.Exists(t, path) || f.state().flushed != 1 {
		t.Fatalf("first flush: %v", err)
	}
}

func TestDevicePurgeBeforeFirstFlushRetriesCleanup(t *testing.T) {
	t.Parallel()
	f, _ := lostDeviceBinding(t)
	path := "users/" + f.uid + "/sync_device_bindings/" + f.sid
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if err := f.privacy.EnqueueConversation(t.Context(), f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	if err := f.purgePass(); err != nil {
		t.Fatal(err)
	}
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": "pending"})
	if err := f.purgePass(); err != nil || !f.waitsForOwner() || !f.db.Exists(t, path) ||
		f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NOT NULL") != 1 {
		t.Fatalf("lost fenced cleanup: %v", err)
	}
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": "cancelled"})
	if err := f.purgePass(); err != nil || f.db.Exists(t, path) {
		t.Fatalf("device witness survived cleanup: %v", err)
	}
	f.checkPurged("recording")
}

func TestCancelledOwnerDeletion(t *testing.T) {
	t.Parallel()
	for _, stage := range []string{"initialize", "recover", "flush", "delete before recovery"} {
		t.Run(stage, func(t *testing.T) {
			t.Parallel()
			setup := lostDeviceBinding
			if stage == "initialize" {
				setup = openDeviceUpload
			}
			f, wire := setup(t)
			if stage == "flush" {
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			f.db.Mark(t, f.uid, map[string]any{"wipe_status": "pending"})
			err := f.publishExternal(f.runtime.writer)
			if err == nil || errors.Is(err, session.ErrDeleted) ||
				f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL") != 1 ||
				f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 ||
				f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
				t.Fatalf("account fence must defer publication and keep speech: %v", err)
			}
			if (stage == "initialize") != (f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL") == 1) {
				t.Fatal("lost initialization attempt state")
			}
			f.db.Mark(t, f.uid, map[string]any{"wipe_status": "cancelled"})
			if stage != "delete before recovery" {
				if stage != "flush" {
					if err := f.publishExternal(f.runtime.writer); err != nil {
						t.Fatal(err)
					}
				}
				if err := f.publishExternal(f.runtime.writer); err != nil || f.state().flushed != 1 {
					t.Fatalf("failed to resume publication: %v", err)
				}
			}
			checkRecordingRemoval(t, f, wire, stage == "delete before recovery")
		})
	}
}

func checkRecordingRemoval(t *testing.T, f *recordFixture, wire sessionAdmissionWire, pendingRecovery bool) {
	t.Helper()
	ctx := t.Context()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Delete(ctx); err != nil {
		t.Fatal(err)
	}
	f.writeTombstone("recording")
	if err := f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	obligations := 1
	if pendingRecovery {
		// Recovery queues the witnessed session separately from the native notice.
		obligations++
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	// Each obligation takes one pass to fence and one to finish.
	for range 2 * obligations {
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NOT NULL") != obligations ||
		f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 ||
		f.db.Exists(t, "users/"+f.uid+"/sync_device_bindings/"+f.sid) {
		t.Fatal("deleted recording left speech or a device binding")
	}
	if code := f.post(f.uid, wire); code != http.StatusGone {
		t.Fatalf("replay after deletion: %d", code)
	}
	if drained, err := f.store.SealEpoch(ctx, f.uid, 1<<40); err != nil || !drained {
		t.Fatalf("epoch blocked: %v", err)
	}
}

// The server removes a live conversation that stayed empty. The words of an upload
// that names it arrive later and get a conversation of their own, once.
func TestNamedUploadOutlivesItsEmptyRecording(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	f.removeConversation("recording")
	if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrInitializeRefused) {
		t.Fatalf("published before the live row had its hour: %v", err)
	}
	var end time.Time
	if err := f.pool.QueryRow(t.Context(), "UPDATE sessions SET last_chunk_at=to_timestamp(capture_end_s) RETURNING last_chunk_at").Scan(&end); err != nil {
		t.Fatal(err)
	}
	f.runtime.writer.Clock = clock.Fixed{T: end.Add(2 * time.Hour)}
	for range 3 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	docs, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Documents(t.Context()).GetAll()
	if err != nil || len(docs) != 1 || docs[0].Ref.ID != f.sid || docs[0].Data()["has_content"] != true || f.state().flushed != 1 {
		t.Fatalf("conversations = %d: %v", len(docs), err)
	}
}
