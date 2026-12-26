package main

import (
	"context"
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type deletedAnswer func(context.Context) (bool, error)

func (f deletedAnswer) Deleted(ctx context.Context, _ queue.Admitting, _ session.Chunk) (bool, error) {
	return f(ctx)
}

// deletedBefore uploads ten seconds from a phone after its owner deleted the conversation of that time.
func deletedBefore(t *testing.T, mark map[string]any) *handoverFixture {
	t.Helper()
	f := newHandoverFixture(t)
	f.gpu.deleted, f.gpu.store.KeepStagedAudio = batchconv.SessionWriter{Docs: f.db.Store}, true
	f.gpu.deletedCheck = time.Minute // A busy test machine can need more than the real limit.
	f.admit()
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"client_device_id":"ios_01234567"}'::jsonb`)
	fields := map[string]any{"created_at": time.Unix(90, 0), "started_at": time.Unix(90, 0), "finished_at": time.Unix(130, 0),
		"deleted_at": time.Unix(180, 0), "client_device_id": "ios_01234567", "client_session_id": nil}
	maps.Copy(fields, mark)
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/gone").Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
	return f
}

// wantUncharged checks that the chunk kept its words and cost its owner nothing.
func (f *handoverFixture) wantUncharged(route session.Route) {
	f.t.Helper()
	row := f.want(session.Complete, route)
	charged := f.one("SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE state='none'")
	metered := f.one("SELECT COALESCE(sum(speech_seconds),0) FROM owner_usage")
	if row.Result == nil || charged+metered+row.SpeechSeconds != 0 {
		f.t.Fatalf("charged %v and %v, speech %v, result %s", charged, metered, row.SpeechSeconds, row.Result)
	}
}

// Its words wait for the publication, which hides them.
func TestSoundOfADeletedConversationIsNotCharged(t *testing.T) {
	k := newKeptAudio(t, true)
	k.gpu.deleted = deletedAnswer(func(context.Context) (bool, error) { return true, nil })
	k.completeGPU()
	k.wantUncharged(session.GPU)
}

func TestSoundOfADeletedConversationFromAVendorIsNotCharged(t *testing.T) {
	f := deletedBefore(t, nil)
	f.failGPU(new(6.0))
	// The check by conversation has its own tests and a short time limit.
	f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) { return false, nil }
	if vendor := (&countingVendor{words: heardWords()}); !f.vendor(session.Modulate, vendor) || vendor.sends != 1 {
		t.Fatalf("%d sends", vendor.sends)
	}
	f.wantUncharged(session.Modulate)
	if text := f.published(); text != "" {
		t.Fatalf("deleted words shown: %q", text)
	}
}

// The phone hears that its file arrived, so it does not send the file again.
func TestUploadWhoseWordsWereHiddenIsCompletedWithoutOne(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(600, clipAt(handoverKeyStart)).Handle
	f.exec(`UPDATE session_chunks SET state='complete',settled_at=now(),speech_seconds=0,result_revision=1,
		metadata=metadata||'{"taken_apart":true,"deleted_time":[[0,10]]}'::jsonb`)
	f.exec("UPDATE sessions SET empty_at=now()")
	status, _ := f.status(handle)
	if status.Status != "completed" || status.Failed != 0 || len(status.Result.New)+len(status.Result.Updated) != 0 {
		t.Fatalf("answer: %+v", status)
	}
	if done, err := f.gpu.store.Finished(t.Context(), []sessionstore.Upload{{UID: "owner", Handle: handle}}); err != nil || len(done) != 1 {
		t.Fatalf("%v %v", done, err)
	}
	if again := f.mustSend(600, clipAt(handoverKeyStart)); again.Inserted {
		t.Fatalf("sent again: %+v", again)
	}
}

// Everything but certainly deleted sound is charged, and so is sound whose check gave no answer.
func TestSoundThatMayNotBeDeletedIsCharged(t *testing.T) {
	for name, mark := range map[string]map[string]any{
		"part of it was not deleted": {"finished_at": time.Unix(102, 0)},
		"another phone":              {"client_device_id": "ios_89abcdef"},
		"no end":                     {"finished_at": nil},
		"deleted before it was said": {"deleted_at": time.Unix(95, 0)},
	} {
		t.Run(name, func(t *testing.T) {
			f := deletedBefore(t, mark)
			if got := f.metered(); got != 6 {
				t.Fatalf("charged %v s", got)
			}
		})
	}
	t.Run("the check fails", func(t *testing.T) {
		f := deletedBefore(t, nil)
		f.gpu.deleted = deletedAnswer(func(context.Context) (bool, error) { return true, errors.New("unavailable") })
		if got := f.metered(); got != 6 {
			t.Fatalf("charged %v s", got)
		}
	})
	t.Run("the check hangs", func(t *testing.T) {
		f := deletedBefore(t, nil)
		f.gpu.deletedCheck = 0
		f.gpu.deleted = deletedAnswer(func(ctx context.Context) (bool, error) {
			<-ctx.Done()
			return true, ctx.Err()
		})
		began := time.Now()
		if got := f.metered(); got != 6 || time.Since(began) > 2*time.Second {
			t.Fatalf("charged %v s after %s", got, time.Since(began))
		}
	})
}

// metered is what six seconds of speech in the fixture's chunk cost its owner.
func (f *handoverFixture) metered() (seconds float64) {
	f.t.Helper()
	f.tenant(func(a queue.Admitting) error {
		chunk, err := f.gpu.store.Lookup(f.t.Context(), a, handoverKey())
		seconds = f.gpu.meteredSpeech(f.t.Context(), a, chunk, 6)
		return err
	})
	return seconds
}
