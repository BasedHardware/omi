package main

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The phone's new upload is accepted, and the worker reads the copy that was there.
func TestAHeldCopySentAgainIsTranscribed(t *testing.T) {
	t.Parallel()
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
	t.Parallel()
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
	t.Parallel()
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
	t.Parallel()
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

// A new upload replaced the copy after the claim. The chunk stays open for the next claim to read it.
func TestAReplacedCopyIsNotTakenForGone(t *testing.T) {
	t.Parallel()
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
	f.want(session.Reserved, session.Modulate)
}
