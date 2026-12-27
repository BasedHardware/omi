package main

import (
	"context"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// cancellingWriter lets the owner delete while a publication is writing.
type cancellingWriter struct {
	batchconv.SessionWriter
	during func()
}

func (w cancellingWriter) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	w.during()
	return w.SessionWriter.Flush(ctx, a, row, chunks)
}

// The request lands on one side of a publication: this one was writing first, so its card is named.
func TestOwnerCancelDuringAPublicationNamesItsCard(t *testing.T) {
	f, _, handle := newUpload(t)
	f.settle()
	if err := f.publishExternal(f.runtime.writer); err != nil {
		t.Fatal(err)
	}
	answer := make(chan cancelReply, 1)
	var early bool
	w := cancellingWriter{f.runtime.writer, func() {
		go func() { answer <- f.cancel(handle) }()
		select {
		case got := <-answer:
			early, answer = true, make(chan cancelReply, 1)
			answer <- got
		case <-time.After(300 * time.Millisecond):
		}
	}}
	if err := f.publishExternal(w); err != nil {
		t.Fatal(err)
	}
	if got := <-answer; early || !got.is(sessionstore.CancelPublished, true, f.sid) {
		t.Fatalf("early %t: %+v", early, got)
	}
}

// matchingWriter lets the owner delete after a publication read the session, before it opens the card.
type matchingWriter struct {
	batchconv.SessionWriter
	match  string
	before func()
}

func (w matchingWriter) MatchDevice(ctx context.Context, a queue.Admitting, row session.Session) (string, error) {
	id, err := w.SessionWriter.MatchDevice(ctx, a, row)
	w.before()
	return id + w.match, err
}

// Without a match no attempt was made, and nothing has to be waited for. With one the marker stays, because an
// older worker opens a card where it is missing.
func TestOwnerCancelBeforeACardIsOpened(t *testing.T) {
	for match, waits := range map[string]int{"": 0, "another-recording": 1} {
		t.Run(match, func(t *testing.T) {
			f, _, handle := newUpload(t)
			var got cancelReply
			if err := f.publishExternal(matchingWriter{f.runtime.writer, match, func() { got = f.cancel(handle) }}); err != nil {
				t.Fatal(err)
			}
			if !got.is(sessionstore.CancelStopped, false) || f.card() {
				t.Fatalf("card %t: %+v", f.card(), got)
			}
			if n := f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NOT NULL"); n != waits {
				t.Fatalf("%d sessions wait for a card that nobody opened", n)
			}
			f.exec("UPDATE sessions SET initialize_started_at=initialize_started_at-interval '6 minutes'")
			f.publishAll()
			if f.card() || f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
				t.Fatal("the card came back")
			}
		})
	}
}

// The answer of the attempt that opened the card was lost. The card is found again and removed.
func TestOwnerCancelRemovesACardWhoseOpeningWasLost(t *testing.T) {
	f, _, handle := newUpload(t)
	if err := f.publishExternal(f.runtime.writer); err != nil || !f.card() {
		t.Fatalf("no placeholder: %v", err)
	}
	f.exec("UPDATE sessions SET conversation_id=NULL,initialize_started_at=now()-interval '6 minutes'")
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%+v", got)
	}
	f.publishAll()
	if f.card() || f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
		t.Fatalf("card %t", f.card())
	}
}

// lostFlush ends a write without its answer, whether or not the conversation got the text.
type lostFlush struct {
	batchconv.SessionWriter
	reached bool
}

func (w lostFlush) Flush(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) error {
	if w.reached {
		if err := w.SessionWriter.Flush(ctx, a, row, chunks); err != nil {
			return err
		}
	}
	return context.DeadlineExceeded
}

// A write whose answer was lost may have reached the conversation. The request waits until the
// publication knows, and no later text is lost behind it.
func TestOwnerCancelWaitsForAWriteWithoutAnAnswer(t *testing.T) {
	for name, tc := range map[string]struct {
		later, reached bool
		words          int
	}{
		"the first write arrived": {reached: true, words: 1},
		"the first write did not": {words: 1},
		"a later write arrived":   {later: true, reached: true, words: 2},
		"a later write did not":   {later: true, words: 2},
	} {
		t.Run(name, func(t *testing.T) {
			f, wire, handle := newUpload(t)
			f.settle()
			if tc.later {
				f.publishAll()
				handle = f.mustSend(wire, 60)
				f.settle()
			} else if err := f.publishExternal(f.runtime.writer); err != nil || !f.card() {
				t.Fatalf("no placeholder: %v", err)
			}
			if err := f.publishExternal(lostFlush{f.runtime.writer, tc.reached}); err == nil {
				t.Fatal("the write was confirmed")
			}
			for range 2 {
				if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
					t.Fatalf("%d stopped: %+v", f.stopped(), got)
				}
			}
			f.publishAll()
			if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) || f.words(f.sid) != tc.words {
				t.Fatalf("%d words: %+v", f.words(f.sid), got)
			}
			next := f.mustSend(wire, 120)
			f.settle()
			f.publishAll()
			if got := f.poll(next); got.Status != "completed" || f.words(f.sid) != tc.words+1 {
				t.Fatalf("the next upload: %+v, %d words", got, f.words(f.sid))
			}
		})
	}
}

// Text of other uploads gets a number that the conversation does not have yet.
func TestOwnerCancelKeepsTheTextOfOtherUploads(t *testing.T) {
	t.Run("in a conversation with text", func(t *testing.T) {
		f, wire, _ := newUpload(t)
		f.settle()
		f.publishAll()
		if got := f.cancel(f.mustSend(wire, 60)); !got.is(sessionstore.CancelStopped, false) {
			t.Fatalf("%+v", got)
		}
		f.publishAll()
		f.mustSend(wire, 120)
		f.settle()
		f.publishAll()
		if state := f.state(); f.words(f.sid) != 2 || state.revision != 2 || state.flushed != 2 {
			t.Fatalf("%d words: %+v", f.words(f.sid), state)
		}
	})
	t.Run("in a placeholder", func(t *testing.T) {
		f, wire, first := newUpload(t)
		if err := f.publishExternal(f.runtime.writer); err != nil || !f.card() {
			t.Fatalf("no placeholder: %v", err)
		}
		f.settle()
		second := f.mustSend(wire, 60)
		f.settle()
		if got := f.cancel(first); !got.is(sessionstore.CancelStopped, false) {
			t.Fatalf("%+v", got)
		}
		f.publishAll()
		third := f.mustSend(wire, 120)
		f.settle()
		f.publishAll()
		if f.poll(second).Status != "completed" || f.poll(third).Status != "completed" || f.words(f.sid) != 2 {
			t.Fatalf("%d words, %+v", f.words(f.sid), f.poll(second))
		}
		f.erase(noHold, nil)
		if got := f.cancel(first); !got.is(sessionstore.CancelStopped, true) || f.poll(first).Reason != "owner_cancelled" {
			t.Fatalf("after another upload used the conversation: %+v", got)
		}
	})
}

// A card that its owner changed stays, without words of the deleted upload.
func TestOwnerCancelLeavesACardThatItsOwnerChanged(t *testing.T) {
	f, _, handle := newUpload(t)
	if err := f.publishExternal(f.runtime.writer); err != nil || !f.card() {
		t.Fatalf("no placeholder: %v", err)
	}
	f.settle()
	f.edit(f.sid, map[string]any{"starred": true})
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%+v", got)
	}
	f.publishAll()
	f.erase(noHold, nil)
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, true) || !f.card() || f.conversation(f.sid)["starred"] != true || f.words(f.sid) != 0 {
		t.Fatalf("card %t: %+v", f.card(), got)
	}
}

// While more text of the upload can still come, its owner cannot know what to delete.
func TestOwnerCancelWaitsForTheRestOfAPublishedUpload(t *testing.T) {
	for name, lose := range map[string]bool{"the rest has words": false, "the rest failed": true} {
		t.Run(name, func(t *testing.T) {
			f, wire, _ := newUpload(t)
			f.settle()
			f.publishAll()
			handle := f.mustSend(wire, 0, 60)
			if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
				t.Fatalf("%d stopped while the rest waits: %+v", f.stopped(), got)
			}
			words := 1
			if lose {
				f.exec("UPDATE session_chunks SET state='failed',settled_at=now(),attempts=3 WHERE state='pending'")
			} else {
				f.settle()
				words = 2
				if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
					t.Fatalf("%d stopped while the text waits: %+v", f.stopped(), got)
				}
				f.publishAll()
			}
			if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) || f.words(f.sid) != words || f.stopped() != 0 || f.staged() != 2 {
				t.Fatalf("%d words, %d stopped: %+v", f.words(f.sid), f.stopped(), got)
			}
		})
	}
}

// A part that failed can still bring text without a new upload, as long as its stored copy is kept.
func TestOwnerCancelWaitsForAPartThatMayStartAgain(t *testing.T) {
	const due = `state='failed',route='modulate',reserved_at=now(),authorized_at=now(),
		metadata=metadata||'{"failure_reason":"error","vendor_resend":"error","second_error_due":true}'`
	for name, tc := range map[string]struct {
		rest  string
		waits bool
	}{
		"its hold ran out":               {"state='failed',allowance_deadline=now()-interval '1 second'", true},
		"its last try is due":            {due, true},
		"it failed without a reason":     {"state='failed',reserved_at=now(),authorized_at=now()", true},
		"it failed for good":             {"state='failed',reserved_at=now(),authorized_at=now(),metadata=metadata||'{\"failure_reason\":\"error\"}'", false},
		"it has no words":                {"state='complete',reserved_at=now(),authorized_at=now()", false},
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

// The owner is sent to a conversation that they can open and delete, or asked to wait.
func TestOwnerCancelNamesOnlyALiveConversation(t *testing.T) {
	published := func(t *testing.T) (*recordFixture, string) {
		t.Helper()
		f, _, handle := newUpload(t)
		f.settle()
		f.publishAll()
		if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) {
			t.Fatalf("published: %+v", got)
		}
		return f, handle
	}
	busy := func(t *testing.T, f *recordFixture, handle string) {
		t.Helper()
		if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.stopped() != 0 {
			t.Fatalf("%d stopped: %+v", f.stopped(), got)
		}
	}
	t.Run("after a merge", func(t *testing.T) {
		f, handle := published(t)
		f.mergeAway(f.sid, "recording")
		if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, "recording") {
			t.Fatalf("merged: %+v", got)
		}
		f.writeTombstone("recording")
		busy(t, f, handle)
	})
	t.Run("after its deletion was accepted", func(t *testing.T) {
		f, handle := published(t)
		f.writeTombstone(f.sid)
		busy(t, f, handle)
	})
	t.Run("after it is gone", func(t *testing.T) {
		f, handle := published(t)
		f.removeConversation(f.sid)
		busy(t, f, handle)
	})
	t.Run("until its cleanup is done", func(t *testing.T) {
		f, handle := published(t)
		if err := f.privacy.EnqueueConversation(t.Context(), f.uid, f.sid); err != nil {
			t.Fatal(err)
		}
		busy(t, f, handle)
		f.writeTombstone(f.sid)
		f.removeConversation(f.sid)
		f.passes(2)
		if got := f.cancel(handle); !got.is(sessionstore.CancelAbsent, false) || f.count("SELECT count(*) FROM session_chunks") != 0 {
			t.Fatalf("after the cleanup: %+v", got)
		}
	})
}

// Rows that an older release wrote, or that something else changed, never make an answer say more than they prove.
func TestOwnerCancelAnswersOnlyWhatTheRowsProve(t *testing.T) {
	const deleted = "UPDATE sessions SET deleted_at=now()"
	ready := func(f *recordFixture, change string) {
		f.settle()
		f.exec("UPDATE sessions SET first_flush_started_at=now()")
		f.exec(change)
	}
	later := func(f *recordFixture, wire sessionAdmissionWire) string {
		f.settle()
		f.publishAll()
		handle := f.mustSend(wire, 60)
		f.settle()
		return handle
	}
	stopped := func(f *recordFixture, handle, change string) {
		f.cancel(handle)
		f.publishAll()
		f.exec(change)
	}
	for name, tc := range map[string]struct {
		before  func(f *recordFixture, wire sessionAdmissionWire, handle string) string
		outcome sessionstore.CancelOutcome
		erased  bool
	}{
		"text without the number of its write": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			ready(f, "UPDATE session_chunks SET result_revision=NULL")
			return handle
		}, sessionstore.CancelBusy, false},
		"a numbered write whose text is gone": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			ready(f, "UPDATE session_chunks SET result=NULL")
			return handle
		}, sessionstore.CancelBusy, false},
		"a conversation written before writes were marked": {func(f *recordFixture, wire sessionAdmissionWire, _ string) string {
			handle := later(f, wire)
			f.exec("UPDATE sessions SET first_flush_started_at=NULL")
			return handle
		}, sessionstore.CancelBusy, false},
		"text that a closed conversation refused": {func(f *recordFixture, wire sessionAdmissionWire, _ string) string {
			handle := later(f, wire)
			f.publishAll()
			f.exec("UPDATE session_chunks SET metadata=metadata||'{\"phone_retry_blocked\":true}' WHERE result_revision=2")
			return handle
		}, sessionstore.CancelStopped, false},
		"a stopped piece whose cleanup is still due": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			stopped(f, handle, "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL")
			return handle
		}, sessionstore.CancelStopped, false},
		"a stopped piece without a cleanup": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			stopped(f, handle, "UPDATE session_chunks SET staging_purge_at=NULL")
			return handle
		}, sessionstore.CancelStopped, false},
		"a deleted conversation that never had the text": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			f.exec(deleted)
			return handle
		}, sessionstore.CancelStopped, false},
		"the same without a copy": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			f.exec(deleted)
			f.exec("UPDATE session_chunks SET object_uri=NULL,object_generation=NULL")
			return handle
		}, sessionstore.CancelStopped, true},
		"a deleted conversation that had the text": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			f.settle()
			f.publishAll()
			f.exec(deleted)
			return handle
		}, sessionstore.CancelBusy, false},
		"a placeholder whose deletion is on its way": {func(f *recordFixture, _ sessionAdmissionWire, handle string) string {
			f.publishAll()
			if err := f.privacy.EnqueueConversation(f.t.Context(), f.uid, f.sid); err != nil || !f.card() {
				f.t.Fatalf("no placeholder: %v", err)
			}
			return handle
		}, sessionstore.CancelBusy, false},
	} {
		t.Run(name, func(t *testing.T) {
			f, wire, handle := newUpload(t)
			handle = tc.before(f, wire, handle)
			before := f.stopped()
			if got := f.cancel(handle); !got.is(tc.outcome, tc.erased) || tc.outcome == sessionstore.CancelBusy && f.stopped() != before {
				t.Fatalf("%d stopped: %+v", f.stopped(), got)
			}
		})
	}
}

// The copies can go before the empty conversation does, and another upload may still need that one.
func TestOwnerCancelReportsAnEmptyConversation(t *testing.T) {
	f, wire, handle := newUpload(t)
	f.publishAll()
	f.exec("UPDATE sessions SET last_chunk_at=now()-interval '3 days'")
	f.cancel(handle)
	if f.count("SELECT count(*) FROM sessions WHERE last_chunk_at>now()-interval '1 hour'") != 1 {
		t.Fatal("publication comes to the empty conversation last")
	}
	f.erase(noHold, nil)
	if got := f.cancel(handle); !f.card() || !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("card %t: %+v", f.card(), got)
	}
	other := f.mustSend(wire, 60)
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, true) || f.open() != 1 {
		t.Fatalf("beside another upload: %+v", got)
	}
	f.cancel(other)
	f.publishAll()
	f.erase(noHold, nil)
	if got := f.cancel(other); f.card() || !got.is(sessionstore.CancelStopped, true) {
		t.Fatalf("card %t: %+v", f.card(), got)
	}
}
