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
	f.privacy.DiscardProvisional = func(ctx context.Context, uid, id string) error {
		if cleanupErr := discard(ctx, uid, id); cleanupErr != nil {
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
		{"named", true, true}, {"device", false, true}, {"named lost notice", true, false}, {"device lost notice", false, false},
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
