package main

import (
	"maps"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f *recordFixture) conversation(id string) map[string]any {
	f.t.Helper()
	snap, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	return snap.Data()
}

func (f *recordFixture) edit(id string, fields map[string]any) {
	f.t.Helper()
	data := f.conversation(id)
	maps.Copy(data, fields)
	f.setConversation(id, data)
}

func (f *recordFixture) publishTwice() {
	f.t.Helper()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			f.t.Fatal(err)
		}
	}
}

// words counts the published chunks whose text a reader of the conversation gets.
func (f *recordFixture) words(id string) int {
	f.t.Helper()
	texts := f.texts(f.conversation(id))
	for _, text := range texts {
		if text != "Batch words." {
			f.t.Fatalf("unexpected text %q", text)
		}
	}
	return len(texts)
}

// checkSuccessor publishes the successor and checks how many chunks each session holds.
func (f *recordFixture) checkSuccessor(first string, kept, moved int) string {
	t := f.t
	t.Helper()
	next := session.SuccessorID(first)
	var stayed, left int
	var closed, quiet bool
	if err := f.pool.QueryRow(t.Context(), `SELECT (SELECT count(*) FROM session_chunks WHERE session_id=$1),
		(SELECT count(*) FROM session_chunks WHERE session_id=$2),closed_at IS NOT NULL,dirty_since IS NULL AND revision=flushed
		FROM sessions WHERE session_id=$1`, first, next).Scan(&stayed, &left, &closed, &quiet); err != nil {
		t.Fatal(err)
	}
	if stayed != kept || left != moved || !closed || !quiet || f.purges() != 0 {
		t.Fatalf("first holds %d, next holds %d, closed %v, quiet %v, purges %d", stayed, left, closed, quiet, f.purges())
	}
	f.sid = next
	f.publishTwice()
	if f.state().dirty || f.words(next) != moved {
		t.Fatalf("successor not published: %+v, %d of %d texts", f.state(), f.words(next), moved)
	}
	if visibility := f.conversation(next)["visibility"]; visibility != nil {
		t.Fatalf("new conversation is not private: %v", visibility)
	}
	return next
}

func TestLateWordsLeaveAConversationThatTakesNoMore(t *testing.T) {
	t.Parallel()
	for name, fields := range map[string]map[string]any{
		"merged":    nil,
		"merging":   {"status": "merging", "transcript_corrections_moved_to": "recording"},
		"shared":    {"visibility": "shared"},
		"public":    {"visibility": "public"},
		"starred":   {"starred": true},
		"renamed":   {"user_title": "Mine"},
		"foldered":  {"folder_user_set": true},
		"corrected": {"has_transcript_corrections": true},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			var before map[string]any
			f := lateWords(t, func(f *recordFixture) {
				if fields == nil {
					f.mergeAway(f.sid, "recording")
					f.edit(f.sid, map[string]any{"sync_batch_session_revision": int64(1)})
				} else {
					f.edit(f.sid, fields)
				}
				before = f.conversation(f.sid)
			})
			first := f.sid
			if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET audio_state='saved'"); err != nil {
				t.Fatal(err)
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if after := f.conversation(first); after["sync_batch_session_revision"] != before["sync_batch_session_revision"] ||
				(fields != nil && f.words(first) != 1) {
				t.Fatal("conversation gained words")
			}
			next := f.checkSuccessor(first, 1, 1)
			// Audio follows the words: a moved piece is owed again under its new conversation.
			var owed []string
			if err := f.pool.QueryRow(t.Context(), `SELECT array_agg(c.session_id) FROM session_chunks c JOIN sessions s USING (uid,session_id)
				WHERE c.audio_state IS NULL AND s.audio_retry_at IS NOT NULL`).Scan(&owed); err != nil || len(owed) != 1 || owed[0] != next {
				t.Fatalf("owed = %v %v", owed, err)
			}

			// A third chunk binds past the closed session.
			_, wire := f, recordAdmission(f.audio, sessionRecordWire{})
			wire.Chunks[0].Meta.ConversationID, wire.Chunks[0].Meta.ClientDeviceID = "recording", "ios_01234567"
			wire.Chunks[0].Capture = recordCapture + 15
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatalf("admit: %d", code)
			}
			if f.settle(); f.sid != next {
				t.Fatalf("bound to %s", f.sid)
			}
		})
	}
}

func TestWordsSettledAfterTheCloseJoinTheSameSuccessor(t *testing.T) {
	t.Parallel()
	f := lateWords(t, func(f *recordFixture) { f.edit(f.sid, map[string]any{"visibility": "shared"}) })
	first := f.sid
	wire := recordAdmission(f.audio, sessionRecordWire{})
	wire.Chunks[0].Meta.ClientDeviceID = "ios_01234567"
	wire.Chunks[0].Capture = recordCapture + 15
	// This chunk joins the first session before the share is noticed, and settles after.
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	f.settle()
	if f.sid != first {
		t.Fatalf("expected a straggler in the first session, got %s", f.sid)
	}
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	f.checkSuccessor(first, 1, 2)
}

func TestShareBeforeAnyWordsKeepsThemPrivate(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	first := f.sid
	f.edit(first, map[string]any{"visibility": "shared"})
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	f.checkSuccessor(first, 0, 1)
	// The shared placeholder never showed anything, so it is removed like any empty one.
	f.sid = first
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	if f.db.Exists(t, "users/"+f.uid+"/conversations/"+first) {
		t.Fatal("empty shared placeholder stayed")
	}
}

func TestSharedRecordingStillGetsItsOwnBatchWords(t *testing.T) {
	t.Parallel()
	f, wire := openDeviceUpload(t)
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	first := f.sid
	f.edit("recording", map[string]any{"visibility": "shared"})
	// Later than the recording, but close enough to share its session.
	wire.Chunks[0].Capture = recordCapture + 60
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	if f.sid != first {
		t.Fatal("chunks did not share a session")
	}
	f.publishTwice()
	if f.words("recording") != 1 {
		t.Fatal("recording lost its batch words")
	}
	if got, ok := f.conversation("recording")["finished_at"].(time.Time); !ok || got.After(time.Unix(recordCapture+30, 0)) {
		t.Fatalf("recording gained later speech: %v", got)
	}
	f.checkSuccessor(first, 1, 1)
}
