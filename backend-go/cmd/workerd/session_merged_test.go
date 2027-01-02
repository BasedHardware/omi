package main

import (
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
)

func (f *recordFixture) setConversation(id string, fields map[string]any) {
	f.t.Helper()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Set(f.t.Context(), fields); err != nil {
		f.t.Fatal(err)
	}
}

func (f *recordFixture) removeConversation(id string) {
	f.t.Helper()
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc(id).Delete(f.t.Context()); err != nil {
		f.t.Fatal(err)
	}
}

func (f *recordFixture) mergeAway(id, into string) {
	f.t.Helper()
	f.setConversation(id, map[string]any{"id": id, "deleted": true, "discarded": true, "sync_merged_into": into,
		"sync_content_revision": int64(2), "sync_batch_session_id": f.sid})
}

func (f *recordFixture) purges() int { return f.count("SELECT count(*) FROM session_privacy_purges") }

func (f *recordFixture) passes(n int) {
	f.t.Helper()
	for range n {
		if err := f.purgePass(); err != nil {
			f.t.Fatal(err)
		}
	}
}

// lateWords publishes one chunk to a conversation of its own, applies the change to that
// conversation, then settles a later chunk of the same session.
func lateWords(t *testing.T, change func(f *recordFixture)) *recordFixture {
	t.Helper()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	if f.state().flushed != 1 {
		t.Fatal("first chunk not published")
	}
	change(f)
	wire.Chunks[0].Capture += 7
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit late chunk: %d", code)
	}
	f.settle()
	return f
}

// inferredPurge marks the session deleted, as a worker that does not follow merges would.
func inferredPurge(t *testing.T, change func(f *recordFixture)) *recordFixture {
	t.Helper()
	f := lateWords(t, change)
	if _, err := f.pool.Exec(t.Context(), "UPDATE sessions SET deleted_at=clock_timestamp()"); err != nil {
		t.Fatal(err)
	}
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE inferred") != 1 {
		t.Fatal("expected one inferred purge")
	}
	return f
}

// checkKept expects the inferred purge to wait without erasing anything or holding up a handback.
func (f *recordFixture) checkKept() {
	f.t.Helper()
	if f.count("SELECT count(*) FROM session_privacy_purges WHERE wait_reason='restore' AND finished_at IS NULL") != 1 || f.purges() != 1 || f.count("SELECT count(*) FROM sessions") != 1 ||
		f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 2 {
		f.t.Fatalf("merged words lost or purge not waiting: %d purges", f.purges())
	}
}

// checkErased also accepts the replay fence that each further chunk of the session leaves.
func (f *recordFixture) checkErased(id string) {
	f.t.Helper()
	if f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 ||
		f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 0 ||
		f.count("SELECT count(*) FROM session_privacy_purges WHERE conversation_id='"+id+"'") != 1 {
		f.t.Fatal("purge incomplete")
	}
}

func TestMergedConversationIsNotPurged(t *testing.T) {
	t.Parallel()
	t.Run("then the survivor is deleted", func(t *testing.T) {
		t.Parallel()
		f := inferredPurge(t, func(f *recordFixture) { f.mergeAway(f.sid, "recording") })
		f.passes(1)
		f.checkKept()
		// Nothing queues the purge again while the survivor lives.
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		f.passes(1)
		f.checkKept()
		// Python tombstones and notifies every absorbed ID with the survivor.
		f.writeTombstone("recording")
		f.removeConversation("recording")
		if err := f.privacy.EnqueueConversation(t.Context(), f.uid, f.sid); err != nil {
			t.Fatal(err)
		}
		f.passes(2)
		f.checkErased(f.sid)
	})
	t.Run("then the account is deleted", func(t *testing.T) {
		t.Parallel()
		f := inferredPurge(t, func(f *recordFixture) { f.mergeAway(f.sid, "recording") })
		f.passes(1)
		f.checkKept()
		if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: f.uid, Revision: time.Now().Truncate(time.Microsecond), Refused: true, Deleting: true}); err != nil {
			t.Fatal(err)
		}
		// One row a pass, and the waiting row takes its turn.
		f.passes(6)
		f.checkErased("")
	})
	t.Run("through two merges", func(t *testing.T) {
		t.Parallel()
		f := inferredPurge(t, func(f *recordFixture) {
			f.mergeAway(f.sid, "middle")
			f.mergeAway("middle", "recording")
		})
		f.passes(1)
		f.checkKept()
		if drained, err := f.store.SealEpoch(t.Context(), f.uid, 1<<40); err != nil || !drained {
			t.Fatalf("a waiting purge holds the epoch open: %t %v", drained, err)
		}
	})
	t.Run("in a loop", func(t *testing.T) {
		t.Parallel()
		f := inferredPurge(t, func(f *recordFixture) {
			f.mergeAway(f.sid, "middle")
			f.mergeAway("middle", f.sid)
		})
		f.passes(1)
		f.checkKept()
	})
}

func TestInferredPurgeErasesRealDeletions(t *testing.T) {
	t.Parallel()
	for name, change := range map[string]func(*recordFixture){
		"removed":      func(f *recordFixture) { f.removeConversation(f.sid) },
		"soft deleted": func(f *recordFixture) { f.setConversation(f.sid, map[string]any{"deleted": true}) },
		"survivor removed": func(f *recordFixture) {
			f.mergeAway(f.sid, "recording")
			f.removeConversation("recording")
		},
		"survivor deletion accepted": func(f *recordFixture) {
			f.mergeAway(f.sid, "recording")
			f.writeTombstone("recording")
		},
		"survivor of two merges removed": func(f *recordFixture) {
			f.mergeAway(f.sid, "middle")
			f.mergeAway("middle", "gone")
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := inferredPurge(t, change)
			f.passes(2)
			f.checkErased(f.sid)
		})
	}
}

func TestMergedRecordingBeforeInitialize(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	f.setConversation("survivor", map[string]any{"deleted": false})
	f.mergeAway("recording", "survivor")
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	if f.purges() != 0 || f.state().flushed != 1 || !f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
		t.Fatal("words of a merged recording were not published on their own")
	}
}

func TestMergedDeviceMatchAfterLostInitialize(t *testing.T) {
	t.Parallel()
	for name, gone := range map[string]bool{"survivor lives": false, "survivor deleted": true} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, _ := lostDeviceBinding(t)
			f.setConversation("survivor", map[string]any{"deleted": false})
			f.mergeAway("recording", "survivor")
			if gone {
				// Deleting the survivor tombstones the absorbed recording.
				f.writeTombstone("recording")
			}
			first := f.sid
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if gone {
				f.passes(2)
				f.checkPurged(first)
				return
			}
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			f.checkSuccessor(first, 0, 1)
		})
	}
}
