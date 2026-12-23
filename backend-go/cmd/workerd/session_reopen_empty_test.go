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
func TestHiddenLiveTextWaitsForAnyDeletion(t *testing.T) {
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
	f, wire := closedUpload(t, false)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatal(code)
	}
	f.closeEmpty(false)
	f.settle()
	f.checkOneConversation()
}

func TestResultReopensALiveSessionOnlyForNewWorkers(t *testing.T) {
	for _, deleted := range []bool{true, false} {
		t.Run(map[bool]string{true: "recording deleted", false: "recording kept"}[deleted], func(t *testing.T) {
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
