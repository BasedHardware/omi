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
	last := f.lastVendorClaim()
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

// lastVendorClaim lets every claim but the last end before its grant.
func (f *resendFixture) lastVendorClaim() (last sessionstore.Lease) {
	f.t.Helper()
	for try := range sessionstore.DefaultMaxAttempts {
		if try > 0 {
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second' WHERE state='reserved'")
		}
		leases, err := f.gpu.claimVendor(f.t.Context(), session.Modulate)
		if err != nil || len(leases) != 1 {
			f.t.Fatalf("vendor claim: %v %v", leases, err)
		}
		last = leases[0]
	}
	return last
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

// The last allowed claim of a copy that is gone ends without a word: its worker died, or the transaction that hands
// the claim back was aborted. The phone may still send the recording again, and its minutes are taken once.
func TestALastTryThatWasNeverGrantedLeavesTheRecordingToThePhone(t *testing.T) {
	for name, aborted := range map[string]bool{"the worker died": false, "the hand-back was aborted": true} {
		t.Run(name, func(t *testing.T) {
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
			last := f.lastVendorClaim()
			if aborted {
				f.exec(`CREATE FUNCTION abort_refund() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
					IF NEW.attempts<OLD.attempts THEN RAISE EXCEPTION 'aborted' USING ERRCODE='40001'; END IF; RETURN NEW; END $$;
					CREATE TRIGGER abort_refund BEFORE UPDATE ON session_chunks FOR EACH ROW EXECUTE FUNCTION abort_refund()`)
				f.duringACleanup(func() {
					err := f.gpu.executeVendor(t.Context(), t.Context(), t.Context(), last, &countingVendor{})
					if !errors.Is(err, session.ErrCopyGone) || !errors.Is(err, queue.ErrState) {
						t.Errorf("read of a copy that is gone: %v", err)
					}
				})
				f.exec("DROP TRIGGER abort_refund ON session_chunks")
			}
			f.want(session.Reserved, session.Modulate)
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second'")
			if leases, err := f.gpu.claimVendor(t.Context(), session.Modulate); err != nil || len(leases) != 0 {
				t.Fatalf("claim without attempts: %v %v", leases, err)
			}
			f.gone.Store(false)
			if status, withheld := f.status(handle); status.Status != "failed" || status.Reason != "allowance_expired" || !withheld {
				t.Fatalf("receipt: %+v withheld %t", status, withheld)
			}
			if receipt := f.mustSend(600, clipAt(handoverKeyStart)); !receipt.Inserted || f.reserved() != taken {
				t.Fatalf("resend: %+v with %v s taken, first %v s", receipt, f.reserved(), taken)
			}
			if n := f.transcribe(); n != 1 {
				t.Fatalf("claimed %d", n)
			}
			f.want(session.Complete, session.GPU)
		})
	}
}

// Only a claim that sent nothing leaves its chunk open, and not once the recording is deleted or its owner refused.
func TestALastTryDoesNotReopenWhatIsOver(t *testing.T) {
	for name, over := range map[string]string{
		"deleted":      "UPDATE sessions SET deleted_at=now()",
		"refused":      "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,true) ON CONFLICT (uid) DO UPDATE SET refused=true",
		"to be erased": "UPDATE session_chunks SET staging_purge_at=now()",
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			f.mustSend(600, clipAt(handoverKeyStart))
			f.failGPU(nil)
			f.lastVendorClaim()
			f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second'")
			if _, err := f.gpu.claimVendor(t.Context(), session.Modulate); err != nil {
				t.Fatal(err)
			}
			f.want(session.Failed, session.Modulate)
			f.exec(over)
			f.tenant(func(a queue.Admitting) error {
				again, _, err := f.gpu.store.Reopenable(t.Context(), a, handoverKey())
				if again {
					t.Error("a new upload may reopen it")
				}
				return err
			})
		})
	}
}

// The worker keeps what the GPU left for a second transcriber, and a recording has no phone that sends it again.
func TestALastTryOfOtherAudioHasNoDeadline(t *testing.T) {
	expire := "UPDATE session_chunks SET lease_until=now()-interval '1 second' WHERE state='reserved'"
	ended := func(f *resendFixture, route session.Route) {
		f.t.Helper()
		f.want(session.Failed, route)
		var open int
		if err := f.pool.QueryRow(f.t.Context(), "SELECT count(allowance_deadline) FROM session_chunks").Scan(&open); err != nil || open != 0 {
			f.t.Fatalf("%d chunks look like a hold that ran out: %v", open, err)
		}
	}
	t.Run("the GPU", func(t *testing.T) {
		f := newResendFixture(t)
		f.mustSend(600, clipAt(handoverKeyStart))
		for want := sessionstore.DefaultMaxAttempts; want >= 0; want-- {
			leases, err := f.gpu.store.ClaimGPU(t.Context(), 1, 1, 7200, time.Minute, sessionstore.DefaultMaxAttempts)
			if err != nil || len(leases) != min(want, 1) {
				t.Fatalf("GPU claim: %v %v", leases, err)
			}
			f.exec(expire)
		}
		ended(f, session.GPU)
	})
	t.Run("a recording", func(t *testing.T) {
		f := newResendFixture(t)
		f.mustSend(600, clipAt(handoverKeyStart))
		f.failGPU(nil)
		f.lastVendorClaim()
		f.exec("UPDATE session_chunks SET kind='native_record'")
		f.exec(expire)
		if _, err := f.gpu.claimVendor(t.Context(), session.Modulate); err != nil {
			t.Fatal(err)
		}
		ended(f, session.Modulate)
	})
}

// An empty Modulate reply has already spent one ordinary send. Losing
// Soniox's last lease before authorization must not buy another Modulate call.
func TestReuploadAfterEmptyModulateUsesOnlyRemainingSend(t *testing.T) {
	f := newResendFixture(t)
	clip := clipAt(handoverKeyStart)
	f.mustSend(600, clip)
	f.failGPU(new(6.0))
	modulate, soniox := &countingVendor{}, &countingVendor{}
	f.vendor(session.Modulate, modulate)
	f.want(session.Pending, session.Soniox)
	f.loseClaimsBeforeGrant(session.Soniox)
	if f.vendor(session.Soniox, soniox) || !f.mustSend(600, clip).Inserted {
		t.Fatal("expected a new upload after losing the last lease")
	}
	if f.one("SELECT count(*) FROM session_chunks WHERE route='gpu'") > 0 {
		f.failGPU(new(6.0))
	}
	f.vendor(session.Modulate, modulate)
	f.vendor(session.Soniox, soniox)
	if modulate.sends != 1 || soniox.sends != 1 {
		t.Fatalf("Modulate sent %d times, Soniox %d", modulate.sends, soniox.sends)
	}
	f.want(session.Complete, session.Soniox)
}

func (f *resendFixture) loseClaimsBeforeGrant(route session.Route) {
	f.t.Helper()
	used := int(f.one("SELECT attempts FROM session_chunks"))
	for range sessionstore.DefaultMaxAttempts - used {
		leases, err := f.gpu.claimVendor(f.t.Context(), route)
		if err != nil || len(leases) != 1 {
			f.t.Fatalf("vendor claim: %v %v", leases, err)
		}
		f.exec("UPDATE session_chunks SET lease_until=now()-interval '1 second' WHERE state='reserved'")
	}
}

func TestReuploadPreservesDirectVendorSpans(t *testing.T) {
	for _, pair := range [][2]session.Route{{session.Modulate, session.Soniox}, {session.Soniox, session.Modulate}} {
		first, second := pair[0], pair[1]
		t.Run(string(first), func(t *testing.T) {
			f := newResendFixture(t)
			clip := clipAt(handoverKeyStart)
			f.mustSend(600, clip)
			f.exec(`UPDATE session_chunks SET route='` + string(first) + `',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'::jsonb`)
			vendor := &countingVendor{}
			f.fail(first, vendor)
			f.want(session.Pending, second)
			f.loseClaimsBeforeGrant(second)
			if f.vendor(second, vendor) || !f.mustSend(600, clip).Inserted {
				t.Fatal("expected a replacement copy")
			}
			f.want(session.Pending, second)
			vendor.words = heardWords()
			if !f.vendor(second, vendor) || vendor.sends != 2 {
				t.Fatalf("got %d vendor calls", vendor.sends)
			}
			f.want(session.Complete, second)
		})
	}
}
