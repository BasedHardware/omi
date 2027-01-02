package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// closeEmpty leaves the row as an older worker did when text landed after closing.
func (f *recordFixture) closeEmpty(live bool) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), "UPDATE sessions SET empty_at=now()-interval '2 days',initialize_started_at=now()-interval '3 days',live=$1", live); err != nil {
		f.t.Fatal(err)
	}
}

// Only a session that was never bound to a recording is open to a first attempt.
func (f *recordFixture) reopenHidden() {
	f.t.Helper()
	if err := f.store.ReopenHidden(f.t.Context()); err != nil || f.count("SELECT count(*) FROM sessions WHERE empty_at IS NULL AND (initialize_started_at IS NOT NULL)=live") != 1 {
		f.t.Fatalf("reopen: %v", err)
	}
}

func TestHiddenTextReachesOneConversation(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.settle()
	f.closeEmpty(false)
	// Without a recording to lose, an unrelated deletion holds nothing back.
	f.writeTombstone("unrelated")
	f.reopenHidden()
	f.checkOneConversation()
}

// The recording a live session was bound to is unknown once it was closed.
func TestHiddenLiveTextWaitsForPossibleDeletion(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name            string
		deleted, before bool
		days            int
		want            bool
	}{
		{"recording deleted", true, false, 0, false},
		{"nothing deleted", false, false, 0, true},
		{"deleted before its audio arrived", true, true, 0, true},
		{"older than tombstones are kept", false, false, 26, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f, _ := openDeviceUpload(t)
			ctx := t.Context()
			// The fixture's clock is years behind Postgres, which stamps the audio.
			f.runtime.writer.Clock = clock.System{}
			f.closeEmpty(true)
			if _, err := f.pool.Exec(ctx, "UPDATE session_chunks SET received_at=received_at-make_interval(days=>$1)", tc.days); err != nil {
				t.Fatal(err)
			}
			if tc.deleted {
				at, id := time.Now(), "recording"
				if tc.before {
					at, id = at.Add(-time.Hour), "earlier"
				} else {
					f.leaveDeletion(id, "")
				}
				if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations").Doc(id).Set(ctx, map[string]any{"deleted_at": at}); err != nil {
					t.Fatal(err)
				}
			}
			f.reopenHidden()
			f.rollBack()
			for range 3 {
				err := f.publishExternal(f.runtime.writer)
				if tc.want && err != nil || !tc.want && !errors.Is(err, session.ErrMissingBinding) {
					t.Fatalf("publish: %v", err)
				}
			}
			if got := f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NOT NULL AND flushed=revision") == 1; got != tc.want {
				t.Fatalf("published = %t", got)
			}
			if f.count("SELECT count(*) FROM sessions WHERE deleted_at IS NULL") != 1 || f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 ||
				f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
				t.Fatal("lost the words or made a second conversation")
			}
		})
	}
}

// Text that lands on a closed session reopens it at once.
func TestResultReopensAnEmptySession(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.closeEmpty(false)
	f.settle()
	f.checkOneConversation()
}

func TestResultReopensALiveSessionOnlyForNewWorkers(t *testing.T) {
	t.Parallel()
	for _, deleted := range []bool{true, false} {
		t.Run(map[bool]string{true: "recording deleted", false: "recording kept"}[deleted], func(t *testing.T) {
			t.Parallel()
			f, wire := closedUpload(t, false)
			data := f.recording()
			data["record_audio_closed"] = false
			if _, err := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations").Doc("recording").Set(t.Context(), data); err != nil {
				t.Fatal(err)
			}
			if code := f.post(f.uid, wire); code != http.StatusOK {
				t.Fatal(code)
			}
			f.runtime.writer.Clock = clock.System{}
			f.closeEmpty(true)
			f.settle()
			f.rollBack()
			if deleted {
				f.leaveDeletion("recording", "tombstone")
			}
			for range 2 {
				if err := f.publishExternal(f.runtime.writer); deleted != errors.Is(err, session.ErrMissingBinding) || !deleted && err != nil {
					t.Fatalf("publish: %v", err)
				}
			}
			if (f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND flushed=revision") == 1) == deleted ||
				f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
				t.Fatal("wrong outcome for the bound recording")
			}
		})
	}
}

// A failed check is not a pass: the words wait and the next attempt reads again.
func TestFailedDeletionCheckIsRetried(t *testing.T) {
	t.Parallel()
	f, _ := openDeviceUpload(t)
	f.runtime.writer.Clock = clock.System{}
	f.closeEmpty(true)
	f.reopenHidden()
	if err := f.publishExternal(unavailableInitialize{f.runtime.writer}); status.Code(err) != codes.Unavailable {
		t.Fatalf("check: %v", err)
	}
	f.rollBack()
	f.expireInitialize()
	for range 2 {
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
	}
	if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND flushed=revision") != 1 {
		t.Fatal("the retry did not publish")
	}
}

func TestHeldAudioReleasedDaysLaterGetsItsConversation(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, false)
	ctx := t.Context()
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	if _, err := f.pool.Exec(ctx, `UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '1 day',
		received_at=received_at-interval '5 days'`); err != nil {
		t.Fatal(err)
	}
	held, err := f.store.PublicationTargets(ctx, time.Now(), 10)
	if err != nil || len(held) != 0 {
		t.Fatalf("held audio was attempted: %v %v", held, err)
	}
	f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
	f.scope(func(a queue.Admitting) error {
		now := time.Now()
		out, releaseErr := f.store.ProcessHeld(ctx, a, "release", sessionstore.AudioPlan{Plan: "unlimited", PaidUntil: now.Add(time.Hour).Unix(), Now: now})
		if releaseErr != nil || out.State != "processing" {
			t.Fatalf("release: %+v %v", out, releaseErr)
		}
		return nil
	})
	f.settle()
	f.checkOneConversation()
}

// Simulate an older worker losing the device binding. The upload can only
// reappear if every deletion excludes its original live recording.
func TestLostMatchDeletionWindow(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		markers []map[string]any
		publish bool
	}{
		{"only later legacy deletions", []map[string]any{{"created_at": time.Hour + time.Microsecond}, {"created_at": 2 * time.Hour}}, true},
		{"at legacy margin", []map[string]any{{"created_at": time.Hour}}, false},
		{"exact start just later", []map[string]any{{"created_at": time.Minute, "started_at": time.Microsecond}}, true},
		{"exact start at end", []map[string]any{{"created_at": 2 * time.Hour, "started_at": time.Duration(0)}}, false},
		{"start moved past the upload by first server audio", []map[string]any{{"created_at": -4 * time.Minute, "started_at": 5 * time.Minute}}, false},
		{"created at end with a later start", []map[string]any{{"created_at": time.Duration(0), "started_at": time.Minute}}, false},
		{"later card beside its own earlier recording", []map[string]any{
			{"created_at": time.Minute, "started_at": time.Minute},
			{"created_at": -4 * time.Minute, "started_at": -4 * time.Minute},
		}, false},
		{"earlier deletion among later ones", []map[string]any{
			{"created_at": 2 * time.Hour},
			{"created_at": -time.Minute},
		}, false},
		{"missing creation", []map[string]any{{"started_at": time.Hour}}, false},
		{"invalid creation", []map[string]any{{"created_at": "bad"}}, false},
		{"unknown start", []map[string]any{{"created_at": 2 * time.Hour, "started_at": nil}}, false},
		{"invalid start", []map[string]any{{"created_at": 2 * time.Hour, "started_at": "bad"}}, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			f, _ := openDeviceUpload(t)
			f.runtime.writer.Clock = clock.System{}
			f.closeEmpty(true)
			ctx := t.Context()
			var end time.Time
			if err := f.pool.QueryRow(ctx, "SELECT to_timestamp(capture_end_s) FROM sessions").Scan(&end); err != nil {
				t.Fatal(err)
			}
			user := f.db.Raw.Collection("users").Doc(f.uid)
			for _, marker := range tc.markers {
				for key, offset := range marker {
					if d, ok := offset.(time.Duration); ok {
						marker[key] = end.Add(d)
					}
				}
				marker["deleted_at"] = time.Now()
				if _, err := user.Collection("deleted_conversations").NewDoc().Set(ctx, marker); err != nil {
					t.Fatal(err)
				}
			}
			f.reopenHidden()
			if tc.publish {
				for range 2 {
					if err := f.publishExternal(f.runtime.writer); err != nil {
						t.Fatal(err)
					}
				}
				if f.count("SELECT count(*) FROM sessions WHERE conversation_id='recording' AND flushed=revision") != 1 ||
					f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
					t.Fatal("did not publish to exactly the original recording")
				}
				return
			}
			for range 2 {
				if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) {
					t.Fatalf("publish: %v", err)
				}
			}
			if f.count("SELECT count(*) FROM sessions WHERE conversation_id IS NULL AND deleted_at IS NULL") != 1 ||
				f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) || f.recording()["sync_batch_session_id"] != nil {
				t.Fatal("a possible deletion did not keep the text hidden")
			}
		})
	}
}

// The surviving conversation can start later than the lost recording.
// Acceptance hides the upload even before the donor's own marker lands.
func TestLostMatchMergedThenDeleted(t *testing.T) {
	t.Parallel()
	f, _ := openDeviceUpload(t)
	f.runtime.writer.Clock = clock.System{}
	f.closeEmpty(true)
	donor := f.recording()
	f.setConversation("survivor", map[string]any{"created_at": time.Now(), "started_at": time.Now(), "sync_merged_from": []any{"recording"}})
	f.mergeAway("recording", "survivor")
	f.reopenHidden()
	user := f.db.Raw.Collection("users").Doc(f.uid)
	survivor, err := user.Collection("conversations").Doc("survivor").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	// The original binding is gone, so recovery has only deletion evidence.
	f.removeConversation("recording")
	f.removeConversation("survivor")
	for _, deleted := range []struct {
		id  string
		row map[string]any
	}{{"survivor", survivor.Data()}, {"recording", donor}} {
		marker := docstore.ConversationTombstone(deleted.id, deleted.row, time.Now())
		if _, err := user.Collection("deleted_conversations").Doc(deleted.id).Set(t.Context(), marker); err != nil {
			t.Fatal(err)
		}
		if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) ||
			f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
			t.Fatalf("deleting %s exposed the lost upload: %v", deleted.id, err)
		}
	}
}

// A legacy survivor alone looks unrelated. Its redirect must protect the
// original recording until deletion writes the donor's own tombstone.
func TestLostMatchLegacySurvivorDuringCleanup(t *testing.T) {
	t.Parallel()
	f, _ := openDeviceUpload(t)
	f.runtime.writer.Clock = clock.System{}
	f.closeEmpty(true)
	f.reopenHidden()
	donor := f.recording()
	f.setConversation("survivor", map[string]any{"created_at": time.Now(), "sync_merged_from": []any{"recording"}})
	// Closing as empty cleared the session binding before the merge.
	f.setConversation("recording", map[string]any{"deleted": true, "sync_merged_into": "survivor"})
	markers := f.db.Raw.Collection("users").Doc(f.uid).Collection("deleted_conversations")
	for _, deleted := range []struct {
		id      string
		created any
	}{{"survivor", time.Now()}, {"recording", donor["created_at"]}} {
		legacy := map[string]any{"created_at": deleted.created, "deleted_at": time.Now()}
		if _, err := markers.Doc(deleted.id).Set(t.Context(), legacy); err != nil {
			t.Fatal(err)
		}
		f.removeConversation(deleted.id)
		if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) ||
			f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
			t.Fatalf("published after deleting %s: %v", deleted.id, err)
		}
	}
}
