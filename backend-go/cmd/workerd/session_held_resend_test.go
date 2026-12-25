package main

import (
	"testing"
	"time"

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
