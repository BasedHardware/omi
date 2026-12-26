package main

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Words that a deletion hid are erased only with the account, or when the owner deletes the conversation that they were
// hidden from (session_owner_delete_test.go). These tests take the other ways out.

// A refusal erases words that no conversation has. It is also written for an ordinary change of the protection
// level, so hidden words must outlive it, and a command during it must not lose them.
func TestHiddenSoundOutlivesARefusal(t *testing.T) {
	for name, tc := range map[string]struct {
		until  int64
		before []string
		steps  []string
		after  []string
	}{
		"refused and allowed again":          {140, nil, []string{"refuse", "allow", "publish", "show"}, []string{"A100. B100."}},
		"asked for during it, and once more": {140, nil, []string{"refuse", "show", "refuse", "allow", "publish", "show"}, []string{"A100. B100."}},
		"refused before they were shown":     {140, nil, []string{"show", "refuse", "allow"}, []string{"A100. B100."}},
		"the same with a part of the piece":  {100, []string{"B100."}, []string{"show", "refuse", "allow"}, []string{"A100.", "B100."}},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, tc.until)
			f.send("", 100)
			f.publish()
			f.wantTexts(tc.before...)
			for i, step := range tc.steps {
				switch step {
				case "refuse", "allow":
					if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(int64(1234+i), 0),
						Refused: step == "refuse", PurgeStaging: step == "refuse"}); err != nil {
						t.Fatal(err)
					}
				case "show":
					f.allow()
					f.show(80, 150)
				case "publish":
					f.publish()
				}
			}
			f.publish()
			f.wantTexts(tc.after...)
		})
	}
}

// A shared conversation takes no more words, so the rest of a partly hidden piece moves to a session of its own. A
// refusal before that one is published erases the rest, as it does with any words that nobody has seen. The hidden
// ones stay.
func TestPartlyHiddenSoundOutlivesARefusalAfterItMoved(t *testing.T) {
	f := openPhoneFixture(t)
	f.send("", 148)
	f.publish()
	f.edit("visibility", "shared")
	f.erase(110, 126)
	f.send("", 124)
	if errs := f.pass(f.writer()); len(errs) > 0 {
		t.Fatal(errs)
	}
	if f.hidden() != 1 || f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'taken_apart' AND result IS NOT NULL") != 1 {
		t.Fatal("no partly hidden piece waits")
	}
	for i, refused := range []bool{true, false} {
		if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(int64(1234+i), 0),
			Refused: refused, PurgeStaging: refused}); err != nil {
			t.Fatal(err)
		}
	}
	f.erasePurged()
	f.publish()
	// The refusal leaves an empty conversation where ordinary words were erased, with or without hidden ones.
	f.wantTexts("", "A148. B148.")
	f.allow()
	if got := f.show(110, 145); got != 1 {
		t.Fatalf("shown %v", got)
	}
	f.publish()
	f.wantTexts("", "A124.", "A148. B148.")
}

// A manual merge marks the sources that were already merged into its own sources (merge_conversations.py,
// record_deletion) as deleted, and no person deleted them. A phone recording is deleted with its last conversation.
// Neither one may take the hidden words with it, whatever order the mark, the next file and the command come in.
func TestHiddenWordsOutliveTheirRecording(t *testing.T) {
	const named = `,"conversation_id":"donor"`
	mark := func(f *handoverFixture) {
		f.t.Helper()
		if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/donor").Set(f.t.Context(), map[string]any{"conversation_id": "donor",
			"created_at": nil, "started_at": nil, "finished_at": nil, "deleted_at": time.Unix(200000, 0),
			"client_device_id": "ios_01234567", "client_session_id": nil}); err != nil {
			f.t.Fatal(err)
		}
	}
	next := func(f *handoverFixture) { f.send(named, 160) }
	notice := func(f *handoverFixture) {
		f.t.Helper()
		if err := f.privacy.EnqueueConversation(f.t.Context(), "owner", "donor"); err != nil {
			f.t.Fatal(err)
		}
	}
	run := func(f *handoverFixture) {
		f.t.Helper()
		for range 4 {
			f.pass(f.writer()) // The donor's session may be refused.
		}
		f.erasePurged()
	}
	command := func(f *handoverFixture) {
		f.t.Helper()
		f.allow()
		if got := f.show(80, 150); got != 1 {
			f.t.Fatalf("lost: the command shows %v", got)
		}
	}
	for name, steps := range map[string][]func(*handoverFixture){
		"nothing else":                         {run, command},
		"mark":                                 {mark, run, command},
		"mark, next file":                      {mark, next, run, command},
		"mark and notice, next file":           {mark, notice, next, run, command},
		"no mark, next file":                   {next, run, command},
		"command, then the mark":               {command, mark, run},
		"command, then the mark and next file": {command, mark, notice, next, run},
	} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			donor := f.db.Raw.Doc("users/owner/conversations/donor")
			if _, err := donor.Set(t.Context(), map[string]any{"id": "donor", "deleted": true, "discarded": true, "sync_merged_into": "kept",
				"client_device_id": "ios_01234567", "data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			f.send(named, 100)
			f.publish()
			f.wantTexts()
			if f.hidden() != 1 {
				t.Fatalf("%v hidden", f.hidden())
			}
			if _, err := donor.Delete(t.Context()); err != nil {
				t.Fatal(err)
			}
			for _, step := range append(steps, run) {
				step(f)
			}
			if !slices.Contains(f.texts(), "A100. B100.") {
				t.Fatalf("lost: %q", f.texts())
			}
		})
	}
}

// lossyWriter removes a session's placeholder once without telling: the reply, or the SQL after it, was lost.
type lossyWriter struct {
	batchconv.SessionWriter
	lost *bool
}

func (w lossyWriter) DiscardEmpty(ctx context.Context, a queue.Admitting, row session.Session) error {
	err := w.SessionWriter.DiscardEmpty(ctx, a, row)
	if err == nil && !*w.lost {
		*w.lost = true
		return context.DeadlineExceeded
	}
	return err
}

// A placeholder that a lost attempt had already removed is no deletion.
func TestHiddenSoundOutlivesALostDiscard(t *testing.T) {
	for _, tc := range []struct {
		name string
		live bool
		next any // The session that a live recording serves after this one.
	}{{"own", false, nil}, {"live", true, nil}, {"live and taken", true, "next-session"}} {
		t.Run(tc.name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			if tc.live {
				f.record()
			}
			f.send("", 100)
			writer, lost := lossyWriter{f.writer(), new(bool)}, 0
			for range 5 {
				failed := len(f.pass(writer))
				if lost += failed; failed > 0 && tc.next != nil {
					f.edit("sync_batch_session_id", tc.next)
				}
			}
			if lost != 1 || f.one("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND live="+fmt.Sprint(tc.live)) != 1 {
				t.Fatalf("%d lost, %v closed, %v deleted", lost, f.one("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL"),
					f.one("SELECT count(*) FROM sessions WHERE deleted_at IS NOT NULL"))
			}
			f.erasePurged()
			f.allow()
			if got := f.show(80, 150); got != 1 {
				t.Fatalf("shown %v", got)
			}
			f.expireAttempts()
			f.publish()
			f.wantTexts("A100. B100.")
		})
	}
}

// Before the lost discard is tried again, the next file joins its session, or the command runs. Then the publication
// finds the placeholder gone, or a recording that is no longer its own.
func TestLostDiscardIsNoDeletionForThePublication(t *testing.T) {
	for _, live := range []bool{false, true} {
		for _, first := range []string{"next file", "command"} {
			t.Run(fmt.Sprintf("%s live=%v", first, live), func(t *testing.T) {
				f := openPhoneFixture(t)
				f.erase(90, 140)
				if live {
					f.record()
				}
				f.send("", 100)
				f.loseDiscard()
				if first == "next file" {
					f.send("", 160)
					f.pass(f.writer())
					if n := f.one("SELECT count(*) FROM sessions WHERE conversation_id IS NULL AND initialize_started_at IS NOT NULL"); n != 1 {
						t.Fatal("the session did not go to recovery, which looks for a deletion")
					}
					f.publishAgain()
					f.wantTexts("A160. B160.")
				}
				f.allow()
				if got := f.show(80, 150); got != 1 {
					t.Fatalf("shown %v", got)
				}
				f.publishAgain()
				if first == "next file" {
					f.wantTexts("A100. B100.", "A160. B160.")
				} else {
					f.wantTexts("A100. B100.")
				}
			})
		}
	}
}

// lossyFlush writes a session's words once without telling: the SQL after the write was lost.
type lossyFlush struct {
	batchconv.SessionWriter
	lost *bool
}

func (w lossyFlush) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	err := w.SessionWriter.Flush(ctx, a, row, chunks)
	if err == nil && !*w.lost {
		*w.lost = true
		return context.DeadlineExceeded
	}
	return err
}

// An upload's first write reached the recording of the phone, its answer was lost, and before the retry the owner
// deletes another conversation of that time. The next upload of the recording is not that write again.
func TestNextUploadIsWrittenAfterALostFirstWrite(t *testing.T) {
	f := openPhoneFixture(t)
	f.record()
	f.send("", 100)
	writer := lossyFlush{f.writer(), new(bool)}
	for range 4 {
		if f.pass(writer); *writer.lost {
			break
		}
	}
	f.wantTexts("A100. B100.")
	f.erase(90, 140)
	f.publish()
	if f.one("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
		t.Fatal("the retry did not hide the words")
	}
	f.send("", 160)
	f.publish()
	f.wantTexts("A100. B100. A160. B160.")
}

// A deletion of the recording still takes the session with it, also when only its notice is left.
func TestLostDiscardThenADeletedRecording(t *testing.T) {
	for _, trace := range []string{"tombstone", "delivered notice", "merged first"} {
		t.Run(trace, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.record()
			f.send("", 100)
			f.loseDiscard()
			f.send("", 160)
			switch trace {
			case "tombstone":
				f.edit("deleted", true)
			case "merged first":
				f.edit("sync_merged_into", "survivor")
				f.edit("deleted", true)
				if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/rec").Set(t.Context(), map[string]any{"conversation_id": "rec",
					"deleted_at": time.Unix(200000, 0)}); err != nil {
					t.Fatal(err)
				}
			default:
				if _, err := f.db.Raw.Doc("users/owner/conversations/rec").Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
				if err := f.privacy.EnqueueConversation(t.Context(), "owner", "rec"); err != nil {
					t.Fatal(err)
				}
			}
			f.publish()
			f.erasePurged()
			if left := f.one("SELECT count(*) FROM session_chunks"); left != 0 || f.hidden() != 1 {
				t.Fatalf("%v pieces outlived their recording, and %v hidden ones", left, f.hidden())
			}
			f.wantTexts()
		})
	}
}

// loseDiscard hides the words and removes their placeholder, but its answer is lost.
func (f *handoverFixture) loseDiscard() {
	f.t.Helper()
	writer, lost := lossyWriter{f.writer(), new(bool)}, 0
	for lost == 0 {
		lost = len(f.pass(writer))
	}
	if !*writer.lost || f.one("SELECT count(*) FROM sessions WHERE empty_at IS NULL AND conversation_id IS NOT NULL") != 1 {
		f.t.Fatal("the discard was not lost")
	}
}

// publishAgain also publishes a session that first waits for its lost write, and erases what is marked for it.
func (f *handoverFixture) publishAgain() {
	f.t.Helper()
	for range 4 {
		for _, err := range f.pass(f.writer()) {
			if !errors.Is(err, session.ErrInitializeAbsent) {
				f.t.Fatal(err)
			}
		}
	}
	f.expireAttempts()
	f.publish()
	f.erasePurged()
}

// Hidden sound had been matched to a recording of the phone. The recording is deleted later, when its last
// conversation goes. The command must not hand the words to that deletion.
func TestHiddenSoundOutlivesItsRecording(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.record()
	f.send("", 100)
	f.publish()
	if f.one("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND live") != 1 {
		t.Fatal("the upload did not meet the recording")
	}
	f.edit("deleted", true)
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/rec").Set(t.Context(), map[string]any{"created_at": time.Unix(50, 0),
		"started_at": time.Unix(50, 0), "finished_at": time.Unix(200, 0), "deleted_at": time.Unix(200000, 0), "client_device_id": "ios_01234567"}); err != nil {
		t.Fatal(err)
	}
	f.erasePurged()
	f.allow()
	if got := f.show(80, 150); got != 1 {
		t.Fatalf("shown %v", got)
	}
	f.expireAttempts()
	f.publish()
	f.erasePurged()
	f.wantTexts("A100. B100.")
}

// record is the phone's own recording from 50 to 200, with 90 to 140 cut out by a deletion.
func (f *handoverFixture) record() {
	f.t.Helper()
	if _, err := f.db.Raw.Doc("users/owner/conversations/rec").Set(f.t.Context(), map[string]any{"id": "rec", "recording": true, "status": "completed",
		"has_content": true, "deleted": false, "client_device_id": "ios_01234567", "data_protection_level": "standard",
		"created_at": time.Unix(50, 0), "started_at": time.Unix(50, 0), "finished_at": time.Unix(200, 0),
		"claims":        []any{map[string]any{"conversation_id": "other", "start": time.Unix(140, 0), "end": time.Unix(200, 0)}},
		"deleted_spans": []any{map[string]any{"conversation_id": "gone", "start": time.Unix(90, 0), "end": time.Unix(140, 0)}}}); err != nil {
		f.t.Fatal(err)
	}
}

// erasePurged runs the cleanup that erases what is marked for it.
func (f *handoverFixture) erasePurged() {
	f.t.Helper()
	purger := sessionPurger{queue: f.gpu.queue, docs: f.db.Store}
	f.privacy.DiscardProvisional = f.writer().ProvisionalCleanup(f.gpu.queue)
	for range 4 {
		f.exec("UPDATE session_privacy_purges SET retry_at=clock_timestamp() WHERE finished_at IS NULL")
		if _, err := f.privacy.Purge(f.t.Context(), sessionprivacy.Eraser{Begin: noHold, Verify: purger.verify, EndToEnd: purger.endToEnd,
			Remove: func(context.Context, string, string) error { return nil }}); err != nil {
			f.t.Fatal(err)
		}
	}
}

// expireAttempts passes the five minutes after which a session's lost first write is made again.
func (f *handoverFixture) expireAttempts() {
	f.exec("UPDATE sessions SET initialize_started_at=initialize_started_at-interval '6 minutes'")
}
