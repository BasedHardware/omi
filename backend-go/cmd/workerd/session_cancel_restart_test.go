package main

import (
	"context"
	"slices"
	"syscall"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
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

// The last vendor try comes a day after two errors, and can still bring words to the conversation.
func TestOwnerCancelWaitsForTheLastVendorTry(t *testing.T) {
	f := newResendFixture(t)
	f.gpu.store.SecondError, f.gpu.store.NativeDocs = true, f.db.Store
	handle := f.mustSend(600, clipAt(handoverKeyStart), clipAt(handoverKeyStart+20)).Handle
	f.exec(`UPDATE session_chunks SET route='modulate',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'
		WHERE chunk_key='` + string(handoverKey()) + "'")
	f.fail(session.Modulate, vendorFault{context.DeadlineExceeded})
	f.fail(session.Soniox, vendorFault{syscall.ECONNREFUSED})
	if n := f.transcribe(); n != 1 || f.one("SELECT count(*) FROM sessions") != 1 {
		t.Fatalf("%d transcribed", n)
	}
	f.gpu.store.Plans = nil
	f.exec("UPDATE sessions SET flushed=revision,dirty_since=NULL")
	f.dueNow()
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
	f.exec("UPDATE sessions SET flushed=revision,dirty_since=NULL")
	if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, "shown") {
		t.Fatalf("after its words were written: %+v", got)
	}
}
