package main

import (
	"context"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type lostInitialize struct {
	batchconv.SessionWriter
	after func()
}

func (w lostInitialize) Initialize(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	target, err := w.SessionWriter.Initialize(ctx, a, row)
	if err != nil {
		return target, err
	}
	w.after()
	return session.Conversation{}, context.DeadlineExceeded
}

func closedUpload(t *testing.T, named bool) (*recordFixture, sessionAdmissionWire) {
	t.Helper()
	f := openRecordFixture(t, nil)
	data := f.recording()
	data["recording"], data["record_audio_closed"], data["client_device_id"] = true, true, "ios_01234567"
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
	wire := recordAdmission(f.audio, sessionRecordWire{})
	wire.Chunks[0].Capture++
	wire.Chunks[0].Meta.ClientDeviceID = "ios_01234567"
	if !named {
		wire.Chunks[0].Meta.ConversationID = ""
	}
	return f, wire
}

func (f *recordFixture) publishExternal(w session.ConversationWriter) error {
	var err error
	f.scope(func(a queue.Admitting) error {
		err = f.store.Publish(f.t.Context(), a, f.sid, time.Now().Add(time.Hour), w)
		return nil
	})
	return err
}

func (f *recordFixture) loseInitialize(wire sessionAdmissionWire) string {
	t, ctx := f.t, f.t.Context()
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	w := lostInitialize{f.runtime.writer, func() {
		// The same exclusive lock is taken by notice enqueue and purge.
		var acquired bool
		if err := f.pool.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", f.uid).Scan(&acquired); err != nil || acquired {
			t.Fatalf("purge could pass initialization: %v", err)
		}
	}}
	if err := f.publishExternal(w); !errors.Is(err, context.DeadlineExceeded) {
		t.Fatalf("lost reply: %v", err)
	}
	doc, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(f.sid).Get(ctx)
	if err != nil || doc.Data()["status"] != "processing" || doc.Data()["sync_batch_session_id"] != f.sid {
		t.Fatalf("missing placeholder: %v", err)
	}
	return f.sid
}

func noHold(context.Context, string) (bool, func(context.Context) error, error) {
	return false, func(context.Context) error { return nil }, nil
}

// waiting reports whether every unfinished purge waits for an open account deletion.
func (f *recordFixture) waitsForOwner() bool {
	return f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") > 0 &&
		f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL AND wait_reason IS DISTINCT FROM 'owner_deleting'") == 0
}

func (f *recordFixture) purgePass() error {
	ctx := f.t.Context()
	if _, err := f.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		return err
	}
	p := sessionPurger{queue: f.queue, docs: f.db.Store}
	_, err := f.privacy.Purge(ctx, sessionprivacy.Eraser{Begin: noHold, Verify: p.verify,
		Remove: func(context.Context, string, string) error { return nil }})
	return err
}

func (f *recordFixture) checkPurged(id string) {
	t := f.t
	var got string
	if err := f.pool.QueryRow(t.Context(), "SELECT conversation_id FROM session_privacy_purges WHERE finished_at IS NOT NULL").Scan(&got); err != nil || got != id ||
		f.count("SELECT count(*) FROM session_privacy_purges") != 1 || f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 {
		t.Fatalf("purge incomplete or wrong identity: %q %v", got, err)
	}
}

func TestNamedPurgeAfterLostInitialize(t *testing.T) {
	f, wire := closedUpload(t, true)
	ctx := t.Context()
	refs := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
	var ids []string
	for i := range 4 {
		wire.Chunks[0].Capture = recordCapture + 1 + float64(i)
		id := f.loseInitialize(wire)
		ids = append(ids, id)
		// Represent prior journal generations, each with its own session.
		if _, err := f.pool.Exec(ctx, "UPDATE sessions SET journal_generation=$1 WHERE session_id=$2", i, id); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NULL") != 4 || f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 4 {
		t.Fatal("missing provisional sessions")
	}
	edited := refs.Doc(ids[1])
	snap, err := edited.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	data["structured"] = map[string]any{"title": "Owner title"}
	if _, err = edited.Set(ctx, data); err != nil {
		t.Fatal(err)
	}
	if _, err = refs.Doc(ids[2]).Delete(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err = refs.Doc("recording").Delete(ctx); err != nil {
		t.Fatal(err)
	}
	if err = f.privacy.EnqueueConversation(ctx, f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	// Even a publisher past its original scope check cannot acknowledge the standalone.
	if err = f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	discard := f.privacy.DiscardProvisional
	lost := false
	f.privacy.DiscardProvisional = func(ctx context.Context, uid, id string, device bool) error {
		if cleanupErr := discard(ctx, uid, id, device); cleanupErr != nil {
			return cleanupErr
		}
		if !lost && id == ids[0] {
			lost = true
			return context.DeadlineExceeded
		}
		return nil
	}
	if err = f.purgePass(); err != nil {
		t.Fatal(err)
	}
	// A refused transaction is not evidence that the placeholder disappeared.
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": "pending"})
	if err = f.purgePass(); err != nil || !f.waitsForOwner() || f.count("SELECT count(*) FROM sessions") != 4 {
		t.Fatalf("owner fence lost cleanup obligation: %v", err)
	}
	f.db.Mark(t, f.uid, map[string]any{"wipe_status": "cancelled"})
	if err = f.purgePass(); !errors.Is(err, context.DeadlineExceeded) || f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NOT NULL") != 4 || f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 1 {
		t.Fatalf("lost cleanup obligation: %v", err)
	}
	if err = f.purgePass(); err != nil {
		t.Fatal(err)
	}
	f.checkPurged("recording")
	for i, id := range ids {
		doc, readErr := refs.Doc(id).Get(ctx)
		if i == 1 {
			if readErr != nil {
				t.Fatal(readErr)
			}
			structured, ok := doc.Data()["structured"].(map[string]any)
			if !ok || doc.Data()["sync_batch_session_id"] != nil || structured["title"] != "Owner title" {
				t.Fatalf("edit lost or still bound: %v", readErr)
			}
		} else if status.Code(readErr) != codes.NotFound {
			t.Fatalf("orphan %d: %v", i, readErr)
		}
	}
}

func TestStandaloneDeletedBeforeInitializeAcknowledgement(t *testing.T) {
	for _, tc := range []struct {
		name          string
		named, notice bool
	}{
		{"named", true, true}, {"device", false, true}, {"named tombstone", true, false}, {"device tombstone", false, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f, wire := closedUpload(t, tc.named)
			ctx := t.Context()
			id := f.loseInitialize(wire)
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Delete(ctx); err != nil {
				t.Fatal(err)
			}
			if tc.notice {
				if err := f.privacy.EnqueueConversation(ctx, f.uid, id); err != nil {
					t.Fatal(err)
				}
			} else {
				f.writeTombstone(id)
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			f.checkPurged(id)
			if f.recording()["sync_content_revision"] != int64(3) {
				t.Fatal("recording changed")
			}
			if code := f.post(f.uid, wire); code != http.StatusGone {
				t.Fatalf("replay: %d", code)
			}
			f.checkPurged(id)
		})
	}
}

func TestDeferredExternalInitializeRetriesAsFirstAttempt(t *testing.T) {
	f, wire := closedUpload(t, true)
	ctx := t.Context()
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	err := pg.InTx(ctx, f.pool, func(tx pgx.Tx) error {
		if _, lockErr := tx.Exec(ctx, "SELECT pg_advisory_xact_lock("+pg.SessionPrivacyLockKey+")", f.uid); lockErr != nil {
			return lockErr
		}
		if publishErr := f.publishExternal(f.runtime.writer); publishErr != nil {
			return publishErr
		}
		if f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NOT NULL") != 0 || f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
			t.Fatal("deferred initialization touched the binding")
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if err = f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if f.count("SELECT count(*) FROM sessions WHERE conversation_id=session_id") != 1 || f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
		t.Fatal("retry inferred deletion instead of creating a standalone")
	}
}

func (f *recordFixture) writeTombstone(id string) {
	f.t.Helper()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc(id).Set(
		f.t.Context(), map[string]any{"conversation_id": id, "deleted_at": time.Now()}); err != nil {
		f.t.Fatal(err)
	}
}

type unavailableInitialize struct{ batchconv.SessionWriter }

func (unavailableInitialize) Initialize(context.Context, queue.Admitting, session.Session) (session.Conversation, error) {
	return session.Conversation{}, status.Error(codes.Unavailable, "never sent")
}

func (f *recordFixture) checkUnresolved(chunks int) {
	t := f.t
	t.Helper()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) || errors.Is(err, session.ErrDeleted) {
			t.Fatalf("ambiguous recovery: %v", err)
		}
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL AND conversation_id IS NULL AND initialize_started_at IS NOT NULL") != 1 ||
		f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != chunks ||
		f.count("SELECT count(*) FROM session_privacy_purges") != 0 ||
		f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.recording()["sync_batch_session_id"] != nil {
		t.Fatal("missing binding erased speech or rebound the session")
	}
}

func TestExternalInitializePolicyRefusal(t *testing.T) {
	for _, downgrade := range []bool{false, true} {
		name := "migration"
		if downgrade {
			name = "downgrade"
		}
		t.Run(name, func(t *testing.T) {
			f, wire := closedUpload(t, true)
			ctx := t.Context()
			user := f.db.Raw.Collection("users").Doc(f.uid)
			if downgrade {
				data := f.recording()
				data["data_protection_level"] = "enhanced"
				if _, err := user.Collection("conversations").Doc("recording").Set(ctx, data); err != nil {
					t.Fatal(err)
				}
			} else if _, err := user.Set(ctx, map[string]any{"data_protection_level": "standard", "migration_status": "running"}); err != nil {
				t.Fatal(err)
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			f.settle()
			for range 2 {
				if err := f.publishExternal(f.runtime.writer); !errors.Is(err, batchconv.ErrPrivacy) {
					t.Fatalf("refusal: %v", err)
				}
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
				if f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL AND deleted_at IS NULL") != 1 ||
					f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 ||
					f.count("SELECT count(*) FROM session_privacy_purges") != 0 || f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
					t.Fatal("policy refusal lost speech or left an ambiguous attempt")
				}
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("replay: %d", code)
			}
			level := "standard"
			if downgrade {
				level = "enhanced"
			}
			if _, err := user.Set(ctx, map[string]any{"data_protection_level": level}); err != nil {
				t.Fatal(err)
			}
			for range 2 {
				if err := f.publishExternal(f.runtime.writer); err != nil {
					t.Fatal(err)
				}
			}
			doc, err := user.Collection("conversations").Doc(f.sid).Get(ctx)
			if err != nil || doc.Data()["data_protection_level"] != level || f.state().flushed != 1 || doc.Data()["has_content"] != true {
				t.Fatalf("publication after policy restored: %v", err)
			}
		})
	}
}

// A phone deletes its file once its upload reads completed, so text that cloud sync off
// erased before it reached a conversation must read failed.
func TestUploadStatusAfterCloudSyncOff(t *testing.T) {
	for name, want := range map[string]string{"published": "completed", "unpublished": "failed"} {
		t.Run(name, func(t *testing.T) {
			f, wire := closedUpload(t, true)
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			f.settle()
			if name == "published" {
				for range 2 {
					if err := f.publishExternal(f.runtime.writer); err != nil {
						t.Fatal(err)
					}
				}
			}
			notice := sessionprivacy.Notice{UID: f.uid, Revision: time.Unix(1234, 0), Refused: true, PurgeStaging: true}
			if err := f.privacy.Apply(t.Context(), notice); err != nil {
				t.Fatal(err)
			}
			var handle string
			if err := f.pool.QueryRow(t.Context(), "SELECT upload_ids[1] FROM session_chunks").Scan(&handle); err != nil {
				t.Fatal(err)
			}
			f.scope(func(a queue.Admitting) error {
				got, err := f.store.Status(t.Context(), a, handle)
				if err != nil || got.Status != want {
					t.Errorf("status = %+v, %v; want %s", got, err, want)
				}
				return nil
			})
		})
	}
}

func TestNamedStandaloneReplayAfterLostReply(t *testing.T) {
	f, first := closedUpload(t, true)
	second := first
	second.Chunks = append([]sessionAudioWire(nil), first.Chunks...)
	second.Chunks[0].Capture += 7
	if code := f.post(f.uid, first); code != http.StatusOK {
		t.Fatalf("admit first: %d", code)
	}
	id := f.loseInitialize(second)
	if f.count("SELECT count(*) FROM sessions") != 1 {
		t.Fatal("chunks did not share a session")
	}
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.checkUnresolved(2)
	f.writeTombstone(id)
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	for pass := range 3 {
		for i, wire := range []sessionAdmissionWire{first, second} {
			if code := f.post(f.uid, wire); code != http.StatusGone {
				t.Fatalf("pass %d replay %d: %d", pass, i, code)
			}
		}
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 ||
		f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NOT NULL AND NOT inferred") != 2 {
		t.Fatal("incomplete purge or missed replay fence")
	}
	adjacent := recordAdmission(f.audio, sessionRecordWire{})
	adjacent.Chunks[0].Capture = second.Chunks[0].Capture + 7
	adjacent.Chunks[0].Meta.ConversationID = ""
	if code := f.post(f.uid, adjacent); code != http.StatusGone {
		t.Fatalf("adjacent targetless: %d", code)
	}
	adjacent.Chunks[0].Meta.ConversationID = "recording"
	if code := f.post(f.uid, adjacent); code != http.StatusOK {
		t.Fatalf("new named chunk: %d", code)
	}
	if code := f.post(f.uid, second); code != http.StatusGone {
		t.Fatalf("replay into new session: %d", code)
	}
}

func TestLostInitializeDeletionIdentity(t *testing.T) {
	for _, name := range []string{"named tombstone", "deleted placeholder", "intact binding"} {
		t.Run(name, func(t *testing.T) {
			f, wire := closedUpload(t, true)
			ctx := t.Context()
			id := f.loseInitialize(wire)
			refs := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
			want := id
			switch name {
			case "named tombstone":
				want = "recording"
				f.writeTombstone(want)
			case "deleted placeholder":
				snap, err := refs.Doc(id).Get(ctx)
				if err != nil {
					t.Fatal(err)
				}
				data := snap.Data()
				data["deleted"] = true
				if _, err = refs.Doc(id).Set(ctx, data); err != nil {
					t.Fatal(err)
				}
			case "intact binding":
				f.writeTombstone("unrelated")
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if name == "intact binding" {
				if f.count("SELECT count(*) FROM sessions WHERE conversation_id=session_id AND deleted_at IS NULL") != 1 ||
					f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
					t.Fatal("failed to acknowledge existing binding")
				}
				return
			}
			for range 2 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			f.checkPurged(want)
			if want == "recording" && f.db.Exists(t, "users/"+f.uid+"/conversations/"+id) {
				t.Fatal("named tombstone left an orphan")
			}
		})
	}
}
