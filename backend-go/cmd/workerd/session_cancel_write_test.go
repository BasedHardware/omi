package main

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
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
	before func()
}

func (w matchingWriter) MatchDevice(ctx context.Context, a queue.Admitting, row session.Session) (string, error) {
	id, err := w.SessionWriter.MatchDevice(ctx, a, row)
	w.before()
	return id, err
}

func TestOwnerCancelBeforeACardIsOpened(t *testing.T) {
	f, _, handle := newUpload(t)
	var got cancelReply
	if err := f.publishExternal(matchingWriter{f.runtime.writer, func() { got = f.cancel(handle) }}); err != nil {
		t.Fatal(err)
	}
	if !got.is(sessionstore.CancelStopped, false) || f.card() {
		t.Fatalf("card %t: %+v", f.card(), got)
	}
	// No attempt was made, so nothing has to be waited for.
	if f.count("SELECT count(*) FROM sessions WHERE initialize_started_at IS NOT NULL") != 0 {
		t.Fatal("the session waits for a card that nobody opened")
	}
	f.publishAll()
	if f.card() || f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
		t.Fatal("the card came back")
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
