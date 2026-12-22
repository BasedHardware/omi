package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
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

func (f *recordFixture) purgePass() error {
	ctx := f.t.Context()
	if _, err := f.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
		return err
	}
	p := sessionPurger{queue: f.queue, docs: f.db.Store}
	_, err := f.privacy.Purge(ctx, func(context.Context, string, string) error { return nil }, p.verifyDeleted)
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
	if err = f.purgePass(); !errors.Is(err, session.ErrDeleted) || f.count("SELECT count(*) FROM sessions") != 4 {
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

// A deleted conversation leaves a tombstone, a notice or both. Any one of them
// stops a retry from creating it again.
func TestExpiredInitializeNeverRestoresADeletion(t *testing.T) {
	for _, trace := range []string{"tombstone", "undelivered notice", "delivered notice"} {
		t.Run(trace, func(t *testing.T) {
			f, wire := closedUpload(t, true)
			ctx := t.Context()
			id := f.loseInitialize(wire)
			f.expireInitialize()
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
			for range 3 {
				err := f.publishExternal(f.runtime.writer)
				if (trace == "undelivered notice") != errors.Is(err, session.ErrMissingBinding) || (err != nil && trace != "undelivered notice") {
					t.Fatalf("publish: %v", err)
				}
				if f.db.Exists(t, "users/"+f.uid+"/conversations/"+id) ||
					f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NULL") != 0 {
					t.Fatal("a retry reopened a deleted conversation")
				}
			}
		})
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
