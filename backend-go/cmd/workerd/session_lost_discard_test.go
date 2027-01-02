package main

import (
	"errors"
	"fmt"
	"testing"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// loseDiscard closes a bound session as empty and fails the SQL commit after the
// conversation was cleaned up, like a worker that stops between the two.
func loseDiscard(t *testing.T, matches bool) (*recordFixture, sessionAdmissionWire) {
	t.Helper()
	ctx := t.Context()
	f, wire := closedUpload(t, false)
	recording := f.recording()
	recording["record_audio_closed"] = !matches
	if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(ctx, recording); err != nil {
		t.Fatal(err)
	}
	f.holdForAllowance(wire)
	if err := f.pool.QueryRow(ctx, "SELECT session_id FROM sessions").Scan(&f.sid); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); err != nil || f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL AND live") == 1 != matches {
		t.Fatalf("not bound: %v", err)
	}
	f.expireHeld()
	if _, err := f.pool.Exec(ctx, `
		CREATE FUNCTION fail_empty() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN RAISE EXCEPTION 'connection lost'; END $$;
		CREATE TRIGGER fail_empty BEFORE UPDATE OF empty_at ON sessions FOR EACH ROW EXECUTE FUNCTION fail_empty()`); err != nil {
		t.Fatal(err)
	}
	if err := f.publishExternal(f.runtime.writer); err == nil {
		t.Fatal("the commit was not lost")
	}
	if _, err := f.pool.Exec(ctx, "DROP TRIGGER fail_empty ON sessions"); err != nil {
		t.Fatal(err)
	}
	if f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL AND empty_at IS NULL") != 1 {
		t.Fatal("the cleanup did not outlive its commit")
	}
	return f, wire
}

func (f *recordFixture) checkNotDeleted() {
	f.t.Helper()
	if f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NOT NULL") != 0 || f.count("SELECT count(*) FROM session_privacy_purges") != 0 {
		f.t.Fatal("the session's own cleanup counted as a deletion")
	}
}

func TestLostEmptyCleanupIsNotADeletion(t *testing.T) {
	t.Parallel()
	for _, late := range []string{"after the retry", "before the retry"} {
		t.Run(late, func(t *testing.T) {
			t.Parallel()
			f, wire := loseDiscard(t, false)
			if late == "after the retry" {
				for range 3 {
					if err := f.publishExternal(f.runtime.writer); err != nil {
						t.Fatal(err)
					}
					f.checkNotDeleted()
				}
				if f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL AND conversation_id IS NULL") != 1 {
					t.Fatal("the retry did not close the session")
				}
			}
			f.resend(wire)
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			f.expireInitialize()
			f.checkOneConversation()
			f.checkNotDeleted()
		})
	}
}

// Every trace a real deletion leaves still ends the session, also inside that window.
func TestLostEmptyCleanupNeverRestoresADeletion(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		trace  string
		speech bool
	}{{"tombstone", true}, {"undelivered notice", true}, {"delivered notice", true}, {"tombstone", false}, {"delivered notice", false}} {
		t.Run(fmt.Sprintf("%s/speech=%t", tc.trace, tc.speech), func(t *testing.T) {
			t.Parallel()
			f, wire := loseDiscard(t, false)
			if tc.speech {
				f.resend(wire)
			}
			// The owner deletes between the crash and the next pass.
			f.leaveDeletion(f.sid, tc.trace)
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			f.expireInitialize()
			f.checkNeverRestored(tc.trace == "undelivered notice")
		})
	}
}

// Go's cleanup also clears the link between an upload and the recording it matched.
func TestLostEmptyCleanupKeepsTheMatchedRecording(t *testing.T) {
	t.Parallel()
	t.Run("speech joins it", func(t *testing.T) {
		t.Parallel()
		f, wire := loseDiscard(t, true)
		f.resend(wire)
		for range 4 {
			f.expireInitialize()
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			f.checkNotDeleted()
		}
		if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND live") != 1 || f.state().flushed != 1 {
			t.Fatal("the speech did not reach its recording")
		}
	})
	// The purge names the recording, so a session that lost it must keep that name.
	for _, speech := range []bool{false, true} {
		t.Run(fmt.Sprintf("deleted before the retry/speech=%t", speech), func(t *testing.T) {
			t.Parallel()
			f, wire := loseDiscard(t, true)
			if speech {
				f.resend(wire)
			}
			f.leaveDeletion("recording", "tombstone")
			if err := f.publishExternal(f.runtime.writer); err != nil {
				t.Fatal(err)
			}
			if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND deleted_at IS NOT NULL") != 1 {
				t.Fatal("the purge can no longer find the session")
			}
			f.leaveDeletion("recording", "delivered notice")
			for range 4 {
				if err := f.purgePass(); err != nil {
					t.Fatal(err)
				}
			}
			if f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 {
				t.Fatal("the deletion left speech behind")
			}
		})
	}
	t.Run("deleted after the retry", func(t *testing.T) {
		t.Parallel()
		f, wire := loseDiscard(t, true)
		f.resend(wire)
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		f.checkNotDeleted()
		f.leaveDeletion("recording", "tombstone")
		f.expireInitialize()
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		f.checkNeverRestored(false)
	})
}

// A pass that cannot read a deletion's records waits. It neither ends the session nor creates for it.
func TestUnreadableDeletionRecordsWait(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		path string
		code codes.Code
	}{
		"tombstone denied":    {"/deleted_conversations/", codes.PermissionDenied},
		"tombstone timed out": {"/deleted_conversations/", codes.DeadlineExceeded},
		"notice denied":       {"/conversation_batch_purge_jobs/", codes.PermissionDenied},
		"notice timed out":    {"/conversation_batch_purge_jobs/", codes.DeadlineExceeded},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, wire := loseDiscard(t, false)
			f.resend(wire)
			f.expireInitialize()
			blind := f.runtime.writer
			blind.Docs = f.db.Refusing(t, tc.code, tc.path)
			if err := f.publishExternal(blind); err != nil {
				t.Fatal(err)
			}
			for range 3 {
				f.expireInitialize()
				err := f.publishExternal(blind)
				if refused, ok := errors.AsType[*docstore.CallError](err); !ok || refused.Code != tc.code.String() {
					t.Fatalf("unreadable records: %v", err)
				}
				f.checkNotDeleted()
				if f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL AND object_uri IS NOT NULL") != 1 {
					t.Fatal("the pass did not wait")
				}
			}
			f.expireInitialize()
			f.checkOneConversation()
			f.checkNotDeleted()
		})
	}
}
