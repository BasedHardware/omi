package main

import (
	"context"
	"slices"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A part that failed can still bring text without a new upload, as long as its stored copy is kept.
func TestOwnerCancelWaitsForAPartThatMayStartAgain(t *testing.T) {
	const due = `state='failed',route='modulate',reservation='r',reserved_at=now(),authorized_at=now(),
		metadata=metadata||'{"failure_reason":"error","vendor_resend":"error","second_error_due":true}'`
	for name, tc := range map[string]struct {
		rest  string
		waits bool
	}{
		"its hold ran out":               {"state='failed',allowance_deadline=now()-interval '1 second'", true},
		"its last try is due":            {due, true},
		"it failed without a reason":     {"state='failed',reservation='r',reserved_at=now(),authorized_at=now()", true},
		"it failed for good":             {"state='failed',reservation='r',reserved_at=now(),authorized_at=now(),metadata=metadata||'{\"failure_reason\":\"error\"}'", false},
		"it has no words":                {"state='complete',reservation='r',reserved_at=now(),authorized_at=now()", false},
		"its copy is about to be erased": {due + ",staging_purge_at=now()", false},
		"its copy is gone":               {due + ",object_uri=NULL,object_generation=NULL", false},
	} {
		t.Run(name, func(t *testing.T) {
			f, wire, _ := newUpload(t)
			f.settle()
			f.publishAll()
			handle := f.mustSend(wire, 0, 60)
			f.exec("UPDATE session_chunks SET settled_at=now()," + tc.rest + " WHERE state='pending'")
			if tc.waits {
				if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
					t.Fatalf("%d stopped: %+v", f.stopped(), got)
				}
				f.exec("UPDATE session_chunks SET object_generation=(extract(epoch FROM now()-interval '14 days')*1000000)::bigint WHERE state='failed'")
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) || f.stopped() != 0 {
				t.Fatalf("%d stopped: %+v", f.stopped(), got)
			}
		})
	}
}

// The answer names a conversation that began only when the owner paid for the rest.
func TestOwnerCancelNamesWhatALaterReleaseBrought(t *testing.T) {
	f, wire, _ := newUpload(t)
	f.settle()
	f.publishAll()
	names := []string{f.sid}
	handle := f.mustSend(wire, 0, 90000)
	if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions WHERE session_id<>$1", f.sid).Scan(&f.sid); err != nil {
		t.Fatal(err)
	}
	names = append(names, f.sid)
	f.exec("UPDATE session_chunks SET ready_at='infinity' WHERE state='pending'")
	f.expireHeld()
	f.publishAll()
	if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) {
		t.Fatalf("after the hold ran out: %+v", got)
	}
	f.store.Plans = &sessionstore.PlanReader{Docs: f.db.Store, Clock: clock.System{}}
	f.store.Copies = everyCopy{}
	claim := session.AllowanceClaim{Funded: true, Period: clock.System{}.Now().UTC().Format("2006-01")}
	if release, err := f.store.ReleasePaid(t.Context(), f.uid, "paid", &claim, false); err != nil || release.Reopened != 1 {
		t.Fatalf("%+v %v", release, err)
	}
	if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) {
		t.Fatalf("after the release: %+v", got)
	}
	f.settle()
	f.publishAll()
	slices.Sort(names)
	if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, names...) || f.words(f.sid) != 1 {
		t.Fatalf("%d words: %+v", f.words(f.sid), got)
	}
}

// The last vendor try comes a day after two errors, and can still bring words to the conversation. One
// that its owner changed in the meantime refuses them for good, which ends the wait as well, and a
// conversation that cannot be written for now does not.
func TestOwnerCancelWaitsForTheLastVendorTry(t *testing.T) {
	for name, tc := range map[string]struct {
		parts   int
		changed bool
		publish func(*resendFixture)
		waits   bool
	}{
		"its words are written":                     {2, false, func(f *resendFixture) { f.exec("UPDATE sessions SET flushed=revision,dirty_since=NULL") }, false},
		"its owner changed the conversation":        {2, true, (*resendFixture).refuseWords, false},
		"its owner changed it and a part waits":     {3, true, (*resendFixture).refuseWords, true},
		"the conversation can't be written for now": {2, true, func(f *resendFixture) { f.publishTry(true) }, true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			f.gpu.store.SecondError, f.gpu.store.NativeDocs = true, f.db.Store
			clips := []session.Audio{clipAt(handoverKeyStart), clipAt(handoverKeyStart + 20), clipAt(handoverKeyStart + 40)}
			handle := f.mustSend(600, clips[:tc.parts]...).Handle
			f.exec(`UPDATE session_chunks SET route='modulate',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'
				WHERE chunk_key='` + string(handoverKey()) + "'")
			f.exec("UPDATE session_chunks SET ready_at=now()+interval '1 day' WHERE capture_start_s=140")
			f.fail(session.Modulate, vendorFault{context.DeadlineExceeded})
			f.fail(session.Soniox, vendorFault{syscall.ECONNREFUSED})
			if n := f.transcribe(); n != 1 || f.one("SELECT count(*) FROM sessions") != 1 {
				t.Fatalf("%d transcribed", n)
			}
			f.gpu.store.Plans = nil
			f.exec("UPDATE sessions SET flushed=revision,dirty_since=NULL")
			f.dueNow()
			f.exec("UPDATE session_chunks SET ready_at=now()+interval '1 day' WHERE capture_start_s=140")
			if tc.changed {
				f.card("shown", map[string]any{"deleted": false, "discarded": false, "user_title": "mine",
					"sync_batch_session_id": f.sessionID(), "sync_batch_session_revision": 1})
			}
			busy := func(when string) {
				t.Helper()
				if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) {
					t.Fatalf("%s: %+v", when, got)
				}
			}
			busy("a try is due")
			f.retryDue()
			busy("it waits for a worker")
			if !f.vendor(session.Modulate, &countingVendor{words: heardWords()}) {
				t.Fatal("no last try")
			}
			busy("its words wait")
			tc.publish(f)
			if tc.waits {
				busy("after the publication")
				return
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, "shown") {
				t.Fatalf("after the last try: %+v", got)
			}
			// Deleting that conversation takes the sound and the words of every part, refused ones too.
			f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','shown')")
			f.eraseStopped()
			if rows := f.one("SELECT count(*) FROM session_chunks"); rows != 0 || len(f.objects.staged) != 0 {
				t.Fatalf("after its deletion: %v rows, %d copies", rows, len(f.objects.staged))
			}
		})
	}
}

func (f *resendFixture) sessionID() (sid string) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT session_id FROM sessions").Scan(&sid); err != nil {
		f.t.Fatal(err)
	}
	return sid
}

// publishTry runs one publication, against a conversation that answers or one that does not.
func (f *resendFixture) publishTry(down bool) {
	f.t.Helper()
	ctx, now, sid := f.t.Context(), clock.System{}.Now(), f.sessionID()
	docs := batchconv.SessionWriter{Docs: f.db.Store, Codec: crypt.New(strings.Repeat("a", 32)), Clock: clock.Fixed{T: now}, Count: func(string, string, int) {}}
	var writer session.ConversationWriter = docs
	if down {
		writer = lostFlush{SessionWriter: docs}
	}
	f.tenant(func(a queue.Admitting) error {
		if err := f.gpu.store.Publish(ctx, a, sid, now.Add(5*time.Minute), writer); (err != nil) != down {
			f.t.Errorf("published: %v", err)
		}
		return nil
	})
}

// refuseWords runs the publication that finds the conversation changed by its owner.
func (f *resendFixture) refuseWords() {
	f.t.Helper()
	f.publishTry(false)
	if f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'phone_retry_blocked'") != 1 || f.one("SELECT count(*) FROM sessions") != 1 {
		f.t.Fatal("the changed conversation took the words, or another one did")
	}
}
