package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

// The owner's own delete of a conversation erases the words that were hidden from it. It is one command, and nothing
// else in the session log or the cleanup may do the same.

// ownerDeletes sends the command that backend/database/hidden_speech_deletions.py owes for a delete request.
func (f *handoverFixture) ownerDeletes(conversations ...string) {
	f.t.Helper()
	if got := f.deleteAnswer(conversations...); got != http.StatusNoContent {
		f.t.Fatalf("the command answers %d", got)
	}
}

func (f *handoverFixture) deleteAnswer(conversations ...string) int {
	f.t.Helper()
	validate := func(context.Context, string, string) (*idtoken.Payload, error) {
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: "trusted"}, nil
	}
	mux := http.NewServeMux()
	registerSessionPrivacy(mux, batchComputeEndpoint{caller: authorizeBatchCompute(validate, "worker-audience", "trusted")}, f.privacy)
	r := httptest.NewRequestWithContext(f.t.Context(), http.MethodPost, sessionPrivacyPath+"/hidden-delete",
		strings.NewReader(`{"version":1,"uid":"owner","conversation_ids":["`+strings.Join(conversations, `","`)+`"]}`))
	r.Header.Set("Authorization", "Bearer token")
	w := httptest.NewRecorder()
	mux.ServeHTTP(w, r)
	return w.Code
}

// ownerErasure is the cleanup, with a legal hold or a failing bucket on demand. It works on what is due.
type ownerErasure struct {
	held    bool
	failure error
	removed []string
}

func (e *ownerErasure) run(f *handoverFixture) (failed error) {
	f.t.Helper()
	for range 4 {
		_, err := f.privacy.Purge(f.t.Context(), sessionprivacy.Eraser{
			Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
				return e.held, func(context.Context) error { return nil }, nil
			},
			Verify:   sessionPurger{queue: f.gpu.queue, docs: f.db.Store}.verify,
			EndToEnd: sessionPurger{queue: f.gpu.queue, docs: f.db.Store}.endToEnd,
			Remove: func(_ context.Context, _, key string) error {
				if e.failure == nil {
					e.removed = append(e.removed, key)
				}
				return e.failure
			}})
		if err != nil {
			failed = err
		}
	}
	return failed
}

// waits is how many hidden words wait to be erased, and why.
func (f *handoverFixture) waits(reason sessionprivacy.WaitReason) (rows int64) {
	f.t.Helper()
	backlog, err := f.privacy.Backlog(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	for _, group := range backlog {
		if group.Kind == "hidden" && group.Reason == reason {
			rows += group.Rows
		}
	}
	return rows
}

func (f *handoverFixture) due() {
	f.exec("UPDATE hidden_speech SET erase_due_at=clock_timestamp() WHERE erase_due_at IS NOT NULL")
}

func (f *handoverFixture) text(sql string) (value string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), sql).Scan(&value); err != nil {
		f.t.Fatal(err)
	}
	return value
}

// Delete, then restore: from the moment the command is accepted the words never come back. They wait for a legal hold
// and for a bucket that fails, and are counted while they do.
func TestTheOwnersDeletionErasesHiddenWords(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 100)
	f.send("", 100)
	f.publish()
	f.wantTexts("B100.")
	copied := f.text("SELECT chunk_key FROM hidden_speech")
	conversation := f.text("SELECT conversation_id FROM sessions")
	f.ownerDeletes("another", "one-more")
	if f.waits(sessionprivacy.WaitPending) != 0 {
		t.Fatal("the deletion of another conversation takes the words")
	}
	f.ownerDeletes(conversation)
	f.allow()
	refused := func(when string) {
		t.Helper()
		if got := f.show(80, 150); got != 0 || f.hidden() != 1 {
			t.Fatalf("%s: the command shows %v, and %v wait", when, got, f.hidden())
		}
		f.after(5 * oneDay)
		if renewed, _ := f.keep(); renewed != 0 {
			t.Fatalf("%s: the copy of the sound is renewed", when)
		}
	}
	if f.waits(sessionprivacy.WaitPending) != 1 {
		t.Fatal("the words are not counted")
	}
	refused("accepted")
	cleanup := &ownerErasure{held: true}
	if err := cleanup.run(f); err != nil || f.waits(sessionprivacy.WaitHeld) != 1 {
		t.Fatalf("under a legal hold: %v, %d wait", err, f.waits(sessionprivacy.WaitHeld))
	}
	refused("held")
	f.due()
	cleanup.held, cleanup.failure = false, errBucket
	if err := cleanup.run(f); err == nil || f.waits(sessionprivacy.WaitStorage) != 1 {
		t.Fatalf("the bucket fails: %v, %d wait", err, f.waits(sessionprivacy.WaitStorage))
	}
	refused("the bucket failed")
	f.due()
	cleanup.failure = nil
	if err := cleanup.run(f); err != nil || f.hidden() != 0 || !slices.Equal(cleanup.removed, []string{copied}) {
		t.Fatalf("%v, %v are left, removed %v", err, f.hidden(), cleanup.removed)
	}
	if got := f.show(80, 150); got != 0 {
		t.Fatalf("erased words come back: %v", got)
	}
	f.publish()
	f.wantTexts("B100.")
}

// The owner deletes the conversation while a publication is hiding words from it, or just before.
func TestTheOwnersDeletionDuringTheHiding(t *testing.T) {
	for _, during := range []bool{false, true} {
		name := map[bool]string{false: "before", true: "during"}[during]
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.send("", 100)
			f.pass(f.writer()) // Creates the conversation, and writes nothing yet.
			conversation := f.text("SELECT conversation_id FROM sessions")
			done := make(chan error, 1)
			if during {
				f.bucket().during = func() {
					go func() {
						done <- f.privacy.DeleteHidden(context.WithoutCancel(t.Context()), "owner", []string{conversation})
					}()
					time.Sleep(200 * time.Millisecond)
				}
			} else {
				done <- f.privacy.DeleteHidden(t.Context(), "owner", []string{conversation})
			}
			f.publish()
			if err := <-done; err != nil {
				t.Fatal(err)
			}
			if f.hidden() != 1 || f.waits(sessionprivacy.WaitPending) != 1 {
				t.Fatalf("%v hidden, %d wait to be erased", f.hidden(), f.waits(sessionprivacy.WaitPending))
			}
			f.allow()
			if got := f.show(80, 150); got != 0 {
				t.Fatalf("deleted words come back: %v", got)
			}
			if err := new(ownerErasure).run(f); err != nil || f.hidden() != 0 {
				t.Fatalf("%v, %v are left", err, f.hidden())
			}
		})
	}
}

// Merge, then delete: the merge and all that the server does with its sources keep the words. The owner's deletion of
// the merged conversation names its sources, and erases them.
func TestTheOwnersDeletionAfterAMerge(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 100)
	f.send("", 100)
	f.publish()
	f.wantTexts("B100.")
	donor := f.text("SELECT conversation_id FROM sessions")
	// What merge_conversations.py and the sweep of a merged recording leave: a mark, a notice, no row.
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+donor).Set(t.Context(), map[string]any{"conversation_id": donor,
		"deleted_at": time.Unix(200000, 0), "client_device_id": "ios_01234567", "client_session_id": nil}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.db.Raw.Doc("users/owner/conversations/" + donor).Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := f.privacy.EnqueueConversation(t.Context(), "owner", donor); err != nil {
		t.Fatal(err)
	}
	f.erasePurged()
	if f.one("SELECT count(*) FROM sessions") != 0 || f.hidden() != 1 || f.waits(sessionprivacy.WaitPending) != 0 {
		t.Fatalf("after the merge: %v hidden, %d wait to be erased", f.hidden(), f.waits(sessionprivacy.WaitPending))
	}
	f.ownerDeletes("merged", donor)
	f.allow()
	if got := f.show(80, 150); got != 0 {
		t.Fatalf("deleted words come back: %v", got)
	}
	if err := new(ownerErasure).run(f); err != nil || f.hidden() != 0 {
		t.Fatalf("%v, %v are left", err, f.hidden())
	}
}

// A session whose words were all hidden loses its conversation: the phone's own recording, which is merged away before
// the next file arrives. It gets another one, and the hidden words belong to that one too, also when the owner deleted it before
// the session was told.
func TestTheOwnersDeletionOfALaterConversation(t *testing.T) {
	for _, first := range []bool{false, true} {
		name := map[bool]string{false: "deleted after the session joined it", true: "deleted before"}[first]
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.record()
			f.send("", 100)
			f.loseDiscard()
			later := f.text("SELECT session_id FROM hidden_speech")
			if f.one("SELECT count(*) FROM hidden_speech WHERE session_id=ANY(conversations)") != 0 {
				t.Fatal("the words were hidden from the later conversation")
			}
			f.edit("sync_merged_into", "survivor")
			f.edit("deleted", true)
			f.send("", 160)
			f.pass(f.writer())
			if first {
				f.ownerDeletes(later)
			}
			f.publishAgain()
			f.wantTexts("A160. B160.")
			if got := f.text("SELECT conversation_id FROM sessions"); got != later {
				t.Fatalf("the session writes to %s", got)
			}
			if !first {
				if f.hidden() != 1 || f.waits(sessionprivacy.WaitPending) != 0 {
					t.Fatal("nobody deleted anything")
				}
				f.ownerDeletes(later)
				f.erasePurged()
			}
			if f.hidden() != 0 {
				t.Fatal("the words of the deleted conversation stay")
			}
		})
	}
}

// An owner that the queue does not know has no hidden words. The account's erasure takes the list of deletions too.
func TestTheListOfDeletionsGoesWithTheAccount(t *testing.T) {
	f := openPhoneFixture(t)
	if f.ownerDeletes("one"); f.one("SELECT count(*) FROM hidden_speech_deletions") != 0 {
		t.Fatal("a deletion of an unknown owner is kept")
	}
	f.send("", 100)
	if f.ownerDeletes("one"); f.one("SELECT count(*) FROM hidden_speech_deletions") != 1 {
		t.Fatal("the deletion is not kept")
	}
	f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')")
	f.erasePurged()
	if f.one("SELECT count(*) FROM hidden_speech_deletions") != 0 {
		t.Fatal("the deletion outlives the account")
	}
}

// markDeleted is one more conversation that the person deleted, by its time.
func (f *handoverFixture) markDeleted(id string, from, until int64, shown bool) {
	f.t.Helper()
	fields := map[string]any{"created_at": time.Unix(from, 0), "started_at": time.Unix(from, 0), "finished_at": time.Unix(until, 0),
		"deleted_at": time.Unix(100000, 0), "client_device_id": "ios_01234567", "client_session_id": nil}
	if shown {
		fields["late_sound_shown_at"] = time.Now()
	}
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+id).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

// A piece that is partly hidden arrives for a conversation that its owner has shared. The rest of the piece, and with it
// the hidden words, belong to the next conversation and never to the shared one.
func TestHiddenWordsFollowTheRestOfTheirPiece(t *testing.T) {
	for _, tc := range []struct {
		name  string
		late  []float64
		bound bool // The next conversation is there already.
		want  []string
		hides float64
	}{
		{"to a new conversation", []float64{124}, false, []string{"B124."}, 1},
		{"with a piece that is hidden whole", []float64{112, 124}, false, []string{"B124."}, 2},
		{"to a conversation that is there", []float64{124}, true, []string{"B124. A160. B160."}, 1}, // Its words come last.
	} {
		for _, shared := range []bool{true, false} {
			t.Run(fmt.Sprintf("%s, shared one deleted: %v", tc.name, shared), func(t *testing.T) {
				f := openPhoneFixture(t)
				f.send("", 148)
				f.publish()
				first := f.text("SELECT conversation_id FROM sessions")
				f.edit("visibility", "shared")
				f.erase(110, 126)
				if tc.bound {
					late := f.upload("", tc.late[0])
					f.send("", 160)
					f.publish()
					late()
				} else {
					f.send("", tc.late...)
				}
				f.publish()
				if got := f.texts(); !slices.Contains(got, "A148. B148.") || !slices.Contains(got, tc.want[0]) || len(got) != 2 {
					t.Fatalf("conversations %q", got)
				}
				if f.hidden() != tc.hides {
					t.Fatalf("%v hidden", f.hidden())
				}
				second := f.text("SELECT conversation_id FROM sessions WHERE conversation_id<>'" + first + "'")
				deleted, left := second, 0.0
				if shared {
					deleted, left = first, tc.hides
				}
				f.ownerDeletes(deleted)
				if err := new(ownerErasure).run(f); err != nil || f.hidden() != left {
					t.Fatalf("%v: %v left, want %v", err, f.hidden(), left)
				}
				f.allow()
				if shown := f.show(100, 145); (shown > 0) != shared {
					t.Fatalf("the restore shows %d", shown)
				}
			})
		}
	}
}

// Words are brought back for a time that is too short, and a second deletion hides some of them again. They still come
// from the conversation they were first hidden from.
func TestWordsHiddenAgainKeepTheirConversation(t *testing.T) {
	f := openPhoneFixture(t)
	f.send("", 148)
	f.publish()
	f.markDeleted("one", 90, 100, false)
	f.markDeleted("two", 112, 118, false)
	f.send("", 100)
	f.publish()
	f.wantTexts("A148. B148.")
	conversation := f.text("SELECT conversation_id FROM sessions")
	f.markDeleted("one", 90, 100, true)
	f.show(90, 105)
	f.publish()
	f.wantTexts("A100.", "A148. B148.")
	if f.hidden() != 1 {
		t.Fatalf("%v hidden, want the word of the second deletion", f.hidden())
	}
	f.ownerDeletes(conversation)
	f.markDeleted("two", 112, 118, true)
	if shown := f.show(90, 120); shown != 0 {
		t.Fatalf("the restore shows %d after the deletion", shown)
	}
	if err := new(ownerErasure).run(f); err != nil || f.hidden() != 0 {
		t.Fatalf("%v, %v left", err, f.hidden())
	}
}

// A conversation can begin with sound that was hidden, or go on after it. It shows nothing of that time, so more late
// sound of the same time stays hidden, whichever session it joins.
func TestAConversationDoesNotOpenTheDeletedTimeItReachesOver(t *testing.T) {
	for name, before := range map[string][]float64{"it begins there": {100, 148}, "it goes on after it": {76, 100, 148}} {
		t.Run(name, func(t *testing.T) {
			f := openPhoneFixture(t)
			f.erase(90, 140)
			f.send("", before...)
			f.publish()
			shown := f.texts()
			f.edit("visibility", "shared")
			f.send("", 160)
			f.publish()
			f.send("", 120)
			f.publish()
			if got := f.texts(); f.hidden() != 2 || len(got) != 2 || !slices.Contains(got, shown[0]) || !slices.Contains(got, "A160. B160.") {
				t.Fatalf("%v hidden, conversations %q", f.hidden(), got)
			}
		})
	}
}

// The restore opens one deletion. Words of another one stay hidden, also when a conversation reaches over them.
func TestTheRestoreOpensOnlyItsOwnDeletion(t *testing.T) {
	f := openPhoneFixture(t)
	f.markDeleted("one", 90, 100, false)
	f.markDeleted("two", 112, 118, false)
	f.send("", 100, 148)
	f.publish()
	f.wantTexts("A148. B148.")
	f.markDeleted("one", 90, 100, true)
	f.show(90, 105)
	f.publish()
	if f.wantTexts("A100.", "A148. B148."); f.hidden() != 1 {
		t.Fatalf("%v hidden", f.hidden())
	}
}

// A card that was cut from the phone's own recording reaches over the deleted time, and the upload joins that recording.
func TestACardOfTheOwnRecordingDoesNotOpenDeletedTime(t *testing.T) {
	f := openPhoneFixture(t)
	f.erase(90, 140)
	f.record()
	if _, err := f.db.Raw.Doc("users/owner/conversations/other").Set(t.Context(), map[string]any{"id": "other", "status": "completed",
		"has_content": true, "deleted": false, "v3_derived": true, "v3_recording_ids": []any{"rec"}, "client_device_id": "ios_01234567",
		"data_protection_level": "standard", "created_at": time.Unix(50, 0), "started_at": time.Unix(50, 0), "finished_at": time.Unix(200, 0)}); err != nil {
		t.Fatal(err)
	}
	f.send("", 100)
	f.publish()
	if f.wantTexts(); f.hidden() != 1 {
		t.Fatalf("%v hidden", f.hidden())
	}
}
