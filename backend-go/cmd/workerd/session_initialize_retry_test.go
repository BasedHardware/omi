package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// expireInitialize moves the last create attempt past Firestore's transaction lifetime.
func (f *recordFixture) expireInitialize() {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), "UPDATE sessions SET initialize_started_at=clock_timestamp()-interval '6 minutes'"); err != nil {
		f.t.Fatal(err)
	}
}

// checkOneConversation publishes until the text lands, then proves that later
// passes leave exactly the native recording and this one conversation.
func (f *recordFixture) checkOneConversation() {
	t, ctx := f.t, f.t.Context()
	t.Helper()
	for range 4 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	docs, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Documents(ctx).GetAll()
	if err != nil || len(docs) != 2 {
		t.Fatalf("conversations = %d %v", len(docs), err)
	}
	doc, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(f.sid).Get(ctx)
	if err != nil || doc.Data()["has_content"] != true || doc.Data()["sync_batch_session_id"] != f.sid || f.state().flushed != 1 ||
		f.recording()["sync_batch_session_id"] != nil {
		t.Fatalf("speech did not reach its one conversation: %v", err)
	}
}

// A create that never landed is made again, and never becomes two.
func TestExternalInitializeUnavailable(t *testing.T) {
	for name, named := range map[string]bool{"named": true, "device": false} {
		t.Run(name, func(t *testing.T) {
			f, wire := closedUpload(t, named)
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			f.settle()
			for range 2 {
				if err := f.publishExternal(unavailableInitialize{f.runtime.writer}); status.Code(err) != codes.Unavailable {
					t.Fatalf("initialization: %v", err)
				}
				// The earlier transaction may still commit, so nothing is created yet.
				f.checkUnresolved(1)
				if code := f.post(f.uid, wire); code != http.StatusOK {
					t.Fatalf("replay: %d", code)
				}
				f.checkUnresolved(1)
				f.expireInitialize()
				if err := f.publishExternal(f.runtime.writer); err != nil ||
					f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL") != 1 ||
					f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
					t.Fatalf("expired attempt must only be cleared: %v", err)
				}
			}
			f.checkOneConversation()
		})
	}
}

// The first create landed and only its reply was lost, however late we look.
func TestLateRetryFindsTheLandedConversation(t *testing.T) {
	f, wire := closedUpload(t, true)
	f.loseInitialize(wire)
	f.expireInitialize()
	f.checkOneConversation()
}

// Create and create again under the same ID: the second write is refused.
func TestSecondInitializeCannotCreateAnotherConversation(t *testing.T) {
	f, wire := closedUpload(t, true)
	f.loseInitialize(wire)
	if _, err := f.pool.Exec(t.Context(), "UPDATE sessions SET initialize_started_at=NULL"); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); !errors.Is(err, docstore.ErrExists) {
		t.Fatalf("second create: %v", err)
	}
	f.checkOneConversation()
}

// leaveDeletion removes a conversation the way an owner's delete does.
func (f *recordFixture) leaveDeletion(id, trace string) {
	t, ctx := f.t, f.t.Context()
	t.Helper()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Delete(ctx); err != nil {
		t.Fatal(err)
	}
	switch trace {
	case "tombstone":
		f.writeTombstone(id)
	case "undelivered notice":
		// go_conversation_purge.arm("record-owner", id)
		key := sha256.Sum256([]byte("go-conversation-notice\x00" + f.uid + "\x00" + id))
		if _, err := f.db.Raw.Collection("conversation_batch_purge_jobs").Doc(hex.EncodeToString(key[:])).Set(ctx,
			map[string]any{"go_owner": f.uid, "conversation_id": id}); err != nil {
			t.Fatal(err)
		}
	case "delivered notice":
		if err := f.privacy.EnqueueConversation(ctx, f.uid, id); err != nil {
			t.Fatal(err)
		}
	}
}

// A deletion in either window of a retried create, before the lost attempt is
// cleared or before the next create, never leaves a conversation behind.
func TestExpiredInitializeNeverRestoresADeletion(t *testing.T) {
	for _, upload := range []string{"standalone", "named", "device match"} {
		for _, window := range []string{"before recovery", "before create"} {
			for _, trace := range []string{"tombstone", "undelivered notice", "delivered notice"} {
				t.Run(upload+"/"+window+"/"+trace, func(t *testing.T) {
					f := lostFirstCreate(t, upload)
					if window == "before create" {
						f.clearAttempt()
					}
					id := "recording"
					if upload == "standalone" {
						id = f.sid
					}
					f.leaveDeletion(id, trace)
					f.checkNeverRestored(trace == "undelivered notice")
				})
			}
		}
	}
}

func lostFirstCreate(t *testing.T, upload string) *recordFixture {
	t.Helper()
	var f *recordFixture
	if upload == "device match" {
		f, _ = openDeviceUpload(t)
	} else {
		var wire sessionAdmissionWire
		f, wire = closedUpload(t, upload == "named")
		if code := f.post(f.uid, wire); code != http.StatusOK {
			t.Fatalf("admit: %d", code)
		}
		f.settle()
	}
	if err := f.publishExternal(unavailableInitialize{f.runtime.writer}); status.Code(err) != codes.Unavailable {
		t.Fatalf("initialization: %v", err)
	}
	f.expireInitialize()
	return f
}

func (f *recordFixture) clearAttempt() {
	f.t.Helper()
	if err := f.publishExternal(f.runtime.writer); err != nil ||
		f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL") != 1 {
		f.t.Fatalf("clear the lost attempt: %v", err)
	}
}

// checkNeverRestored publishes past the deletion. An undelivered notice keeps the
// words until SQL has the purge; every other trace ends the session.
func (f *recordFixture) checkNeverRestored(waiting bool) {
	t := f.t
	t.Helper()
	for range 3 {
		if err := f.publishExternal(f.runtime.writer); err != nil && (!waiting || !errors.Is(err, session.ErrInitializeRefused)) {
			t.Fatalf("publish: %v", err)
		}
		if f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL") != 0 {
			t.Fatal("a retry restored a deleted conversation")
		}
	}
	if waiting {
		if f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL") != 1 || f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 {
			t.Fatal("an undelivered notice ended the session early")
		}
		return
	}
	for range 4 {
		if err := f.purgePass(); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 {
		t.Fatal("the deletion left speech behind")
	}
}

// The retry of a device upload still joins its recording when nothing was deleted.
func TestExpiredDeviceMatchJoinsItsRecording(t *testing.T) {
	f := lostFirstCreate(t, "device match")
	f.clearAttempt()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND live") != 1 || f.state().flushed != 1 ||
		f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
		t.Fatal("retry lost its recording")
	}
}

// An attempt made before matches were saved cannot rule out a deleted recording.
func TestUnsavedDeviceMatchIsNeverRetried(t *testing.T) {
	f := lostFirstCreate(t, "device match")
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET metadata=metadata-'device_target'"); err != nil {
		t.Fatal(err)
	}
	f.leaveDeletion("recording", "tombstone")
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) ||
			f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NOT NULL AND conversation_id IS NULL") != 1 {
			t.Fatalf("retried without its match: %v", err)
		}
	}
}
