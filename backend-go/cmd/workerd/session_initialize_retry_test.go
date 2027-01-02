package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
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
	t.Parallel()
	for name, named := range map[string]bool{"named": true, "device": false} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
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
			}
			f.checkOneConversation()
		})
	}
}

// The first create landed and only its reply was lost, however late we look.
func TestLateRetryFindsTheLandedConversation(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	f.loseInitialize(wire)
	f.expireInitialize()
	f.checkOneConversation()
}

// Create and create again under the same ID: the second write is refused.
func TestSecondInitializeCannotCreateAnotherConversation(t *testing.T) {
	t.Parallel()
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

// deletingWriter lets the owner delete between recovery and the retried create.
type deletingWriter struct {
	batchconv.SessionWriter
	remove func()
}

func (w deletingWriter) Initialize(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	w.remove()
	return w.SessionWriter.Initialize(ctx, a, row)
}

// oldWorker publishes as a worker from before retries did: it creates only for a
// session with no attempt, and otherwise only looks for a landed conversation.
type oldWorker struct {
	batchconv.SessionWriter
	t *testing.T
}

func (w oldWorker) Initialize(context.Context, queue.Admitting, session.Session) (session.Conversation, error) {
	w.t.Error("an older worker could create without the new checks")
	return session.Conversation{}, session.ErrInitializeRefused
}

func (w oldWorker) Recover(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	target, err := w.SessionWriter.Recover(ctx, a, row)
	if errors.Is(err, session.ErrInitializeAbsent) {
		err = session.ErrMissingBinding
	}
	return target, err
}

// rollBack runs the older worker for a while. It must leave the words waiting.
func (f *recordFixture) rollBack() {
	f.t.Helper()
	for range 2 {
		if err := f.publishExternal(oldWorker{f.runtime.writer, f.t}); !errors.Is(err, session.ErrMissingBinding) {
			f.t.Fatalf("older worker: %v", err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL AND empty_at IS NULL AND conversation_id IS NULL AND initialize_started_at IS NOT NULL") != 1 ||
		f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 {
		f.t.Fatal("a rollback lost the session")
	}
}

// A deletion in either window of a retried create, before recovery or between
// recovery and the create, never leaves a conversation behind.
func TestExpiredInitializeNeverRestoresADeletion(t *testing.T) {
	t.Parallel()
	for _, upload := range []string{"standalone", "named", "device match"} {
		for _, window := range []string{"before recovery", "before create"} {
			for _, trace := range []string{"tombstone", "undelivered notice", "delivered notice"} {
				if window == "before create" && trace == "delivered notice" {
					continue // Delivery waits for the lock this create holds.
				}
				t.Run(upload+"/"+window+"/"+trace, func(t *testing.T) {
					t.Parallel()
					f := lostFirstCreate(t, upload)
					id := "recording"
					if upload == "standalone" {
						id = f.sid
					}
					f.rollBack()
					if window == "before create" {
						err := f.publishExternal(deletingWriter{f.runtime.writer, func() { f.leaveDeletion(id, trace) }})
						if (trace == "undelivered notice") != errors.Is(err, session.ErrInitializeRefused) {
							t.Fatalf("create after a deletion: %v", err)
						}
					} else {
						f.leaveDeletion(id, trace)
					}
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

// checkNeverRestored publishes past the deletion. An undelivered notice keeps the
// words until SQL has the purge; every other trace ends the session.
func (f *recordFixture) checkNeverRestored(waiting bool) {
	t := f.t
	t.Helper()
	for range 3 {
		if err := f.publishExternal(f.runtime.writer); err != nil && (!waiting || !errors.Is(err, session.ErrInitializeRefused) && !errors.Is(err, session.ErrMissingBinding)) {
			t.Fatalf("publish: %v", err)
		}
		if f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL") != 0 {
			t.Fatal("a retry restored a deleted conversation")
		}
		if f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL") != 0 {
			t.Fatal("a retry left the session open to an older worker")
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

// The retry of a device upload still joins its recording when nothing was deleted,
// also after a rollback.
func TestExpiredDeviceMatchJoinsItsRecording(t *testing.T) {
	t.Parallel()
	f := lostFirstCreate(t, "device match")
	f.rollBack()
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
	t.Parallel()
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
