package main

import (
	"context"
	"errors"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The phone's new upload is accepted, and the worker reads the copy that was there.
func TestAHeldCopySentAgainIsTranscribed(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds()
	f.objects.held = true
	old := f.want(session.Failed, session.GPU).Object
	receipt := f.mustSend(600, clipAt(handoverKeyStart))
	if !receipt.Inserted || receipt.Handle != handle || f.want(session.Pending, session.GPU).Object != old || f.objects.replaced != 0 {
		t.Fatalf("resend: %+v after %d replaced copies", receipt, f.objects.replaced)
	}
	if status, withheld := f.status(handle); status.Status != "queued" || withheld {
		t.Fatalf("receipt after the resend: %+v withheld %t", status, withheld)
	}
	if n := f.transcribe(); n != 1 {
		t.Fatalf("claimed %d", n)
	}
	f.want(session.Complete, session.GPU)
}

// The bucket keeps a copy under a hold past its age and refuses to replace it, so the hold on a
// new upload runs from that upload.
func TestAHeldCopySentAgainWithoutMinutesGetsItsFullTime(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds() // the copy is past six days now
	f.objects.held = true
	f.mustSend(0, clipAt(handoverKeyStart))
	left := f.one("SELECT extract(epoch FROM allowance_deadline-now())::float8 FROM session_chunks WHERE ready_at='infinity' AND settled_at IS NULL")
	if left < 5.9*86400 || left > 6*86400+60 || f.objects.replaced != 0 {
		t.Fatalf("held for %v s after %d replaced copies", left, f.objects.replaced)
	}
	if status, withheld := f.status(handle); status.Reason != "allowance_held" || status.Failed != 0 || withheld {
		t.Fatalf("held again: %+v withheld %t", status, withheld)
	}
}

// A copy that another upload wrote days ago and left without a hold ends with its age, so the
// new hold ends before the bucket deletes it.
func TestAnotherUploadsOldCopyKeepsItsOwnTime(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(0, clipAt(handoverKeyStart))
	f.expireHolds()
	for key := range f.objects.staged {
		f.objects.staged[key] = time.Now().Add(-3 * 24 * time.Hour).UnixMicro()
	}
	f.mustSend(0, clipAt(handoverKeyStart))
	left := f.one("SELECT extract(epoch FROM allowance_deadline-now())::float8 FROM session_chunks WHERE ready_at='infinity' AND settled_at IS NULL")
	if left < 2.9*86400 || left > 3*86400+60 || f.objects.replaced != 0 {
		t.Fatalf("held for %v s after %d replaced copies", left, f.objects.replaced)
	}
}

// readGone deletes the copy and hands the chunk to a vendor whose worker finds nothing to read.
func (f *resendFixture) readGone() {
	f.t.Helper()
	clear(f.objects.staged)
	f.gone.Store(true)
	defer f.gone.Store(false)
	f.failGPU(nil)
	leases, err := f.gpu.claimVendor(f.t.Context(), session.Modulate)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("vendor claim: %v %v", leases, err)
	}
	if err = f.gpu.executeVendor(f.t.Context(), f.t.Context(), f.t.Context(), leases[0], &countingVendor{}); !errors.Is(err, session.ErrCopyGone) {
		f.t.Fatalf("read of a copy that is gone: %v", err)
	}
}

// The hold ended early and the bucket deleted the old copy before a worker read it. The phone may
// send the recording again, and its minutes are taken once.
func TestAHeldCopyThatIsGoneMayBeSentAgain(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds()
	f.objects.held = true
	f.mustSend(600, clipAt(handoverKeyStart))
	taken := f.reserved()
	f.objects.held = false
	f.readGone()
	if status, withheld := f.status(handle); status.Status != "failed" || status.Reason != "allowance_expired" || !withheld {
		t.Fatalf("receipt of a copy that is gone: %+v withheld %t", status, withheld)
	}
	if receipt := f.mustSend(600, clipAt(handoverKeyStart)); !receipt.Inserted || len(f.objects.staged) != 1 || f.reserved() != taken {
		t.Fatalf("resend: %+v with %d copies and %v s taken, first %v s", receipt, len(f.objects.staged), f.reserved(), taken)
	}
	if n := f.transcribe(); n != 1 {
		t.Fatalf("claimed %d", n)
	}
	f.want(session.Complete, session.GPU)
}

// A new upload replaced the copy after the claim. The chunk goes back for the next claim to read it.
func TestAReplacedCopyIsNotTakenForGone(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(600, clipAt(handoverKeyStart))
	f.failGPU(nil)
	leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
	if err != nil || len(leases) != 1 {
		t.Fatalf("vendor claim: %v %v", leases, err)
	}
	f.exec("UPDATE session_chunks SET object_generation=object_generation+1")
	f.tenant(func(a queue.Admitting) error {
		closed, err := f.gpu.store.CloseCopyGone(t.Context(), a, leases[0])
		if closed {
			t.Error("closed a chunk with a newer copy")
		}
		return err
	})
	f.want(session.Pending, session.Modulate)
	if used := f.one("SELECT attempts FROM session_chunks"); used != 0 {
		t.Fatalf("the read of a replaced copy used up %v attempts", used)
	}
}

// A cleanup of another recording holds the owner while the last allowed claim finds no copy. The phone may
// still send the recording again, and its minutes are taken once.
func TestACopyThatIsGoneMayBeSentAgainAfterACleanupOnItsLastTry(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.expireHolds()
	f.objects.held = true
	f.mustSend(600, clipAt(handoverKeyStart))
	taken := f.reserved()
	f.objects.held = false
	clear(f.objects.staged)
	f.gone.Store(true)
	f.failGPU(nil)
	var last sessionstore.Lease
	for try := range sessionstore.DefaultMaxAttempts {
		if try > 0 {
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second' WHERE state='reserved'")
		}
		leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
		if err != nil || len(leases) != 1 {
			t.Fatalf("vendor claim: %v %v", leases, err)
		}
		last = leases[0]
	}
	read := func(held sessionstore.Lease) error {
		return f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), held, &countingVendor{})
	}
	f.duringACleanup(func() {
		if err := read(last); !errors.Is(err, session.ErrCopyGone) || !errors.Is(err, queue.ErrState) {
			t.Errorf("read of a copy that is gone during a cleanup: %v", err)
		}
	})
	f.want(session.Pending, session.Modulate)
	if f.reserved() != taken {
		t.Fatalf("%v s taken while the recording waits, first %v s", f.reserved(), taken)
	}
	f.exec("UPDATE session_chunks SET ready_at=now()")
	leases, err := f.gpu.claimVendor(t.Context(), session.Modulate)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim after the cleanup: %v %v", leases, err)
	}
	if err = read(leases[0]); !errors.Is(err, session.ErrCopyGone) || errors.Is(err, queue.ErrState) {
		t.Fatalf("read of a copy that is gone after the cleanup: %v", err)
	}
	f.gone.Store(false)
	if status, withheld := f.status(handle); status.Reason != "allowance_expired" || !withheld || f.reserved() != 0 {
		t.Fatalf("receipt of a copy that is gone: %+v withheld %t with %v s taken", status, withheld, f.reserved())
	}
	if receipt := f.mustSend(600, clipAt(handoverKeyStart)); !receipt.Inserted || f.reserved() != taken {
		t.Fatalf("resend: %+v with %v s taken, first %v s", receipt, f.reserved(), taken)
	}
	if n := f.transcribe(); n != 1 {
		t.Fatalf("claimed %d", n)
	}
	f.want(session.Complete, session.GPU)
}

// duringACleanup deletes another recording of the owner and calls do while that cleanup holds the owner.
func (f *resendFixture) duringACleanup(do func()) {
	f.t.Helper()
	other := clipAt(handoverKeyStart + 7200)
	f.mustSend(0, other)
	f.exec("UPDATE sessions SET conversation_id='other' WHERE capture_start_s>" + strconv.Itoa(handoverKeyStart+3600))
	privacy := sessionprivacy.New(f.pool)
	if err := privacy.EnqueueConversation(f.t.Context(), "owner", "other"); err != nil {
		f.t.Fatal(err)
	}
	ran := 0
	eraser := sessionprivacy.Eraser{
		Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
			return false, func(context.Context) error { return nil }, nil
		},
		Failed: func(err error) { f.t.Error(err) },
		Remove: func(context.Context, string, string) error { ran++; do(); return nil },
	}
	for range 4 {
		if _, err := privacy.Purge(f.t.Context(), eraser); err != nil {
			f.t.Fatal(err)
		}
	}
	if ran != 1 || f.one("SELECT count(*) FROM session_chunks") != 1 {
		f.t.Fatalf("the cleanup removed %d copies", ran)
	}
}
