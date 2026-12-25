package main

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// notice tells the store the owner's settings, each with a later revision.
func (f *resendFixture) notice(n sessionprivacy.Notice) {
	f.t.Helper()
	f.notices++
	n.UID, n.Generation, n.Revision = "owner", f.notices, time.Unix(1000+f.notices, 0)
	if err := f.privacy.Apply(f.t.Context(), n); err != nil {
		f.t.Fatal(err)
	}
}

// eraseWaiting ends waiting audio as cloud sync off did before accepted audio was still transcribed,
// and lets the cleanup erase it.
func (f *resendFixture) eraseWaiting() {
	f.t.Helper()
	f.notice(sessionprivacy.Notice{Refused: true, PurgeStaging: true})
	if f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND staging_purge_at IS NOT NULL") == 0 {
		f.t.Fatal("nothing to erase")
	}
	f.exec("UPDATE session_chunks SET staging_purge_at=NULL,object_uri=NULL,object_generation=NULL WHERE staging_purge_at IS NOT NULL")
	f.objects.staged = map[session.IdempotencyKey]int64{}
}

func (f *resendFixture) cloudSyncOn() { f.t.Helper(); f.notice(sessionprivacy.Notice{}) }

func TestAudioErasedByCloudSyncOffIsTranscribedWhenSentAgain(t *testing.T) {
	for name, tc := range map[string]struct {
		left    int64 // minutes at the first upload
		expired bool  // the hold ran out before the switch
	}{
		"it waited for minutes":            {},
		"its hold had run out":             {expired: true},
		"it had minutes and waited to run": {left: 600},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(tc.left, clipAt(handoverKeyStart)).Handle
			if tc.expired {
				f.expireHolds()
			}
			f.eraseWaiting()
			if _, err := f.send(600, clipAt(handoverKeyStart)); !errors.Is(err, queue.ErrErased) {
				t.Fatalf("taken while cloud sync is off: %v", err)
			}
			f.want(session.Failed, session.GPU)
			f.cloudSyncOn()
			// The receipt lets the phone's retry through.
			if status, withheld := f.status(handle); status.Status != "failed" || !withheld {
				t.Fatalf("cloud sync on: %+v withheld %t", status, withheld)
			}
			receipt := f.mustSend(600, clipAt(handoverKeyStart))
			row := f.want(session.Pending, session.GPU)
			if !receipt.Inserted || receipt.Handle != handle || row.Object.URI == "" || row.Object.Generation != f.objects.staged[row.Key] || f.reserved() != 10 {
				t.Fatalf("resend: %+v object %+v reserved %v", receipt, row.Object, f.reserved())
			}
			if n := f.transcribe(); n != 1 {
				t.Fatalf("claimed %d", n)
			}
			f.want(session.Complete, session.GPU)
			if f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 0 {
				t.Fatal("completed audio reopened")
			}
			if calls, reserved := f.one("SELECT paid_calls FROM owner_usage"), f.reserved(); calls != 1 || reserved != 4 {
				t.Fatalf("charged %v calls, %v seconds reserved", calls, reserved)
			}
		})
	}
}

// Another upload may have given the erased chunk's minutes back first. They are returned once.
func TestErasedAudioReturnsItsMinutesOnce(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(600, clipAt(handoverKeyStart))
	f.eraseWaiting()
	f.cloudSyncOn()
	f.mustSend(600, clipAt(5000))
	if f.reserved() != 10 {
		t.Fatalf("reserved %v beside the erased chunk", f.reserved())
	}
	f.mustSend(600, clipAt(handoverKeyStart))
	if f.reserved() != 20 {
		t.Fatalf("reserved %v for two clips", f.reserved())
	}
}

func TestAudioErasedByCloudSyncOffIsHeldWhenSentAgainWithoutMinutes(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.eraseWaiting()
	f.cloudSyncOn()
	f.mustSend(0, clipAt(handoverKeyStart))
	if status, withheld := f.status(handle); status.Reason != "allowance_held" || status.Failed != 0 || withheld || f.transcribe() != 0 || f.reserved() != 0 {
		t.Fatalf("resend without minutes: %+v withheld %t reserved %v", status, withheld, f.reserved())
	}
	left := f.one("SELECT extract(epoch FROM allowance_deadline-now())::float8 FROM session_chunks WHERE ready_at='infinity' AND settled_at IS NULL")
	if left < 5.9*86400 || left > 6*86400+60 {
		t.Fatalf("held for %v s, want the ordinary six days", left)
	}
}

func TestErasedAudioStaysClosed(t *testing.T) {
	grace := sessionprivacy.Notice{Refused: true}
	for name, tc := range map[string]struct {
		change  func(*resendFixture)
		refused bool // the upload itself is refused
	}{
		"its conversation was deleted": {change: func(f *resendFixture) { f.exec("UPDATE sessions SET deleted_at=now()") }},
		"a deletion of it is queued": {change: func(f *resendFixture) {
			f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions")
		}},
		"the account waits for deletion": {refused: true, change: func(f *resendFixture) { f.notice(grace) }},
		"the account is being deleted": {refused: true, change: func(f *resendFixture) {
			f.notice(sessionprivacy.Notice{Refused: true, Deleting: true})
		}},
		"it had been sent": {change: func(f *resendFixture) {
			f.exec("UPDATE session_chunks SET reservation='1',reserved_at=now(),authorized_at=now(),paid=true")
		}},
		"it had been tried": {change: func(f *resendFixture) { f.exec("UPDATE session_chunks SET attempts=3") }},
		"it has a result":   {change: func(f *resendFixture) { f.exec(`UPDATE session_chunks SET result='{"words":[]}'`) }},
		"a cleanup is due":  {change: func(f *resendFixture) { f.exec("UPDATE session_chunks SET staging_purge_at=now()+interval '1 hour'") }},
		"it is journal audio": {change: func(f *resendFixture) {
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"journal_content":"x"}'`)
		}},
		"a conversation already has it": {change: func(f *resendFixture) {
			f.exec(`UPDATE session_chunks SET metadata=metadata||'{"already_recorded":9}'`)
		}},
		"the server still names a copy": {change: func(f *resendFixture) {
			f.exec("UPDATE session_chunks SET object_uri='gs://test/copy',object_generation=1,allowance_deadline=now()+interval '1 day'")
		}},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
			f.eraseWaiting()
			f.cloudSyncOn()
			tc.change(f)
			receipt, err := f.send(600, clipAt(handoverKeyStart))
			if tc.refused != errors.Is(err, queue.ErrErased) || !tc.refused && err != nil || receipt.Inserted || f.reserved() != 0 {
				t.Fatalf("resend: %+v %v, reserved %v", receipt, err, f.reserved())
			}
			if tc.refused {
				return
			}
			f.want(session.Failed, session.GPU)
			if _, withheld := f.status(handle); withheld || f.transcribe() != 0 || len(f.objects.staged) != 0 {
				t.Fatalf("withheld %t, staged %d", withheld, len(f.objects.staged))
			}
		})
	}
}
