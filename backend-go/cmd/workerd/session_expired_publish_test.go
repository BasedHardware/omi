package main

import (
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// holdAndExpire uploads the wire while the owner is out of minutes and lets the hold run out.
func (f *recordFixture) holdAndExpire(wire sessionAdmissionWire) {
	f.t.Helper()
	f.holdForAllowance(wire)
	f.expireHeld()
}

func (f *recordFixture) holdForAllowance(wire sessionAdmissionWire) {
	t := f.t
	t.Helper()
	f.store.SecondTranscriber = true
	if err := f.queue.HoldCondition(t.Context(), f.uid, queue.Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
}

func (f *recordFixture) expireHeld() {
	t := f.t
	t.Helper()
	if _, err := f.pool.Exec(t.Context(), "UPDATE session_chunks SET allowance_deadline=now()-interval '1 second' WHERE state='pending'"); err != nil {
		t.Fatal(err)
	}
	if leases, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute); err != nil || len(leases) != 0 ||
		f.count("SELECT count(*) FROM session_chunks WHERE state='failed'") != 1 {
		t.Fatalf("not expired: %v %v", leases, err)
	}
	if err := f.queue.Release(t.Context(), f.uid, queue.Entitlement, 2); err != nil {
		t.Fatal(err)
	}
}

func (f *recordFixture) resend(wire sessionAdmissionWire) {
	f.t.Helper()
	if code := f.post(f.uid, wire); code != http.StatusOK {
		f.t.Fatalf("resend: %d", code)
	}
	f.settle()
}

func TestExpiredResendReachesItsConversation(t *testing.T) {
	t.Parallel()
	t.Run("closed as empty", func(t *testing.T) {
		t.Parallel()
		f, wire := closedUpload(t, false)
		f.holdAndExpire(wire)
		if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions").Scan(&f.sid); err != nil {
			t.Fatal(err)
		}
		if err := f.publishExternal(f.runtime.writer); err != nil || f.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL") != 1 {
			t.Fatalf("not closed as empty: %v", err)
		}
		f.resend(wire)
		f.checkOneConversation()
	})
	published := func(t *testing.T) (*recordFixture, sessionAdmissionWire) {
		t.Helper()
		f, wire := closedUpload(t, true)
		if code := f.post(f.uid, wire); code != http.StatusOK {
			t.Fatalf("admit: %d", code)
		}
		f.settle()
		f.publishTwice()
		wire.Chunks[0].Capture += 7
		f.holdAndExpire(wire)
		return f, wire
	}
	t.Run("already published", func(t *testing.T) {
		t.Parallel()
		f, wire := published(t)
		f.resend(wire)
		f.publishTwice()
		if got := f.words(f.sid); got != 2 || f.count("SELECT count(*) FROM sessions") != 1 {
			t.Fatalf("%d texts", got)
		}
	})
	t.Run("takes no more speech", func(t *testing.T) {
		t.Parallel()
		f, wire := published(t)
		first := f.sid
		f.edit(first, map[string]any{"visibility": "shared"})
		f.resend(wire)
		if err := f.publishExternal(f.runtime.writer); err != nil {
			t.Fatal(err)
		}
		f.checkSuccessor(first, 1, 1)
		if got := f.words(first); got != 1 {
			t.Fatalf("finished conversation has %d texts", got)
		}
	})
	t.Run("bound to a recording deleted since", func(t *testing.T) {
		t.Parallel()
		f, wire := closedUpload(t, false)
		f.runtime.writer.Clock = clock.System{}
		f.holdAndExpire(wire)
		f.closeEmpty(true)
		f.leaveDeletion("recording", "tombstone")
		f.resend(wire)
		f.rollBack()
		for range 2 {
			if err := f.publishExternal(f.runtime.writer); !errors.Is(err, session.ErrMissingBinding) {
				t.Fatalf("publish: %v", err)
			}
		}
		if f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
			t.Fatal("a deleted recording came back")
		}
	})
}
