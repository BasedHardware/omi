package sessionstore

import (
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (f coverFixture) storage(setting any, plan map[string]any) {
	f.t.Helper()
	user := map[string]any{"private_cloud_sync_enabled": setting}
	if plan != nil {
		user["subscription"] = plan
	}
	if _, err := f.docs.Raw.Doc("users/owner").Set(f.t.Context(), user); err != nil {
		f.t.Fatal(err)
	}
}

// Workerd got no notice that the owner switched storage off. A release of older audio reads the setting itself.
func TestAReleaseOfOlderAudioReadsTheStorageSetting(t *testing.T) {
	for _, age := range []string{"1 day", "23 days", "30 days", "59 days"} {
		t.Run(age, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			admitRecording(t, f.Store, "owner", 5000, 40) // still held
			f.bucket.held = true
			f.exec(`UPDATE session_chunks SET received_at=clock_timestamp()-$1::interval,
				object_generation=(extract(epoch FROM clock_timestamp()-$1::interval)*1000000)::bigint WHERE state='failed'`, age)
			for _, setting := range []any{false, "unreadable"} {
				f.storage(setting, nil)
				for _, dryRun := range []bool{true, false} {
					if got := f.release("off", session.AllowanceClaim{Seconds: 500}, dryRun); got != (PaidRelease{State: "none", StorageOff: true}) {
						t.Fatalf("storage %v, dry run %t = %+v", setting, dryRun, got)
					}
				}
			}
			if n, reserved := f.transcribe(5), f.one(monthlyReserved); n != 0 || reserved != 0 {
				t.Fatalf("transcribed %d, reserved %v", n, reserved)
			}
			f.storage(true, nil)
			if got := f.release("on", fullCover, false); got.Chunks != 2 || got.Reopened != 1 {
				t.Fatalf("storage on = %+v", got)
			}
		})
	}
}

// Storage switched off ends the keeping of audio, not the transcription of what was sent before (#30426). A payment
// releases that, with the edge's decision or without one, and never older audio.
func TestAPaymentReleasesHeldAudioAfterStorageWasSwitchedOff(t *testing.T) {
	unlimited := map[string]any{"plan": "unlimited", "status": "active", "current_period_end": time.Date(2027, 3, 1, 0, 0, 0, 0, time.UTC).Unix()}
	for name, tc := range map[string]struct {
		claim            *session.AllowanceClaim
		age              string
		chunks, reopened int64
	}{
		"with a decision":                {&session.AllowanceClaim{Funded: true, Period: "2026-12"}, "1 day", 2, 1},
		"with a decision, old held copy": {&session.AllowanceClaim{Funded: true, Period: "2026-12"}, "30 days", 1, 0},
		"by the plan that workerd reads": {nil, "1 day", 1, 0},
	} {
		for _, noticed := range []bool{true, false} {
			t.Run(fmt.Sprintf("%s, notice arrived %t", name, noticed), func(t *testing.T) {
				f := newCoverFixture(t)
				admitRecording(t, f.Store, "owner", 1000, 40)
				f.expire("owner")
				admitRecording(t, f.Store, "owner", 5000, 40) // still held
				f.bucket.held = true
				f.exec(`UPDATE session_chunks SET received_at=clock_timestamp()-$1::interval,
					object_generation=(extract(epoch FROM clock_timestamp()-$1::interval)*1000000)::bigint WHERE state='failed'`, tc.age)
				f.storage(false, unlimited)
				if noticed {
					f.exec(`INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging)
						VALUES ('owner',now(),0,'',false,false,true)`)
				}
				for _, dryRun := range []bool{true, false} {
					got, err := f.ReleasePaid(t.Context(), "owner", "payment", tc.claim, dryRun)
					if err != nil || got.State != "processing" || got.Chunks != tc.chunks || got.Reopened != tc.reopened {
						t.Fatalf("dry run %t = %+v %v", dryRun, got, err)
					}
				}
				if n := f.transcribe(5); n != int(tc.chunks) {
					t.Fatalf("transcribed %d", n)
				}
			})
		}
	}
}

// A copy that was gone gave its minutes back. Once it is readable again, the next release
// reserves them anew, and settling gives back what that one did not use.
func TestAudioReleasedAgainAfterItsCopyWasGoneIsSettledAgain(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	limited := session.AllowanceClaim{Seconds: 100}
	f.release("one", limited, false)
	f.closeCopyGone()
	if reserved := f.one(monthlyReserved); reserved != 0 {
		t.Fatalf("reserved for a copy that is gone = %v", reserved)
	}
	if got := f.release("two", limited, false); got.Reopened != 1 {
		t.Fatalf("second = %+v", got)
	}
	if n := f.transcribe(7); n != 1 {
		t.Fatalf("transcribed %d", n)
	}
	if speech, reserved := f.one(ownerSpeechTotal), f.one(monthlyReserved); speech != 7 || reserved != 7 {
		t.Fatalf("speech %v, reserved %v", speech, reserved)
	}
}

// Minutes that were given back once are not given back again when a release without a limit takes the audio.
func TestAnUnlimitedReleaseGivesNoMinutesBackTwice(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	limited := session.AllowanceClaim{Seconds: 500}
	f.release("one", limited, false)
	f.closeCopyGone()
	f.exec(`UPDATE session_audio_reservations SET seconds=100 WHERE request_key='monthly:2026-12'`) // the owner's other audio
	if got := f.release("unlimited", fullCover, false); got.Reopened != 1 {
		t.Fatalf("unlimited = %+v", got)
	}
	if n := f.transcribe(7); n != 1 {
		t.Fatalf("transcribed %d", n)
	}
	f.release("settle", limited, false)
	if reserved := f.one(monthlyReserved); reserved != 100 {
		t.Fatalf("the other audio's 100 s became %v", reserved)
	}
}

// closeCopyGone lets a worker claim the released chunk and find no copy.
func (f coverFixture) closeCopyGone() {
	f.t.Helper()
	leases, err := f.Claim(f.t.Context(), session.GPU, 1, 120, time.Minute)
	if err != nil || len(leases) != 1 {
		f.t.Fatal(leases, err)
	}
	if err := f.queue.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error {
		_, err := f.CloseCopyGone(f.t.Context(), sc.Admitting(), leases[0])
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
}

// A legal hold, or a mark that a recording must not be opened, keeps the copy and the chunk closed.
func TestACopyUnderAnotherHoldStaysClosed(t *testing.T) {
	for name, age := range map[string]string{"recent": "1 day", "old": "40 days"} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.exec(`UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-$1::interval)*1000000)::bigint`, age)
			f.bucket.barred = true
			if got := f.release("barred", fullCover, false); got != (PaidRelease{State: "none", Gone: 1}) {
				t.Fatalf("under another hold = %+v", got)
			}
			f.bucket.barred, f.bucket.held = false, true
			if got := f.release("ours", fullCover, false); got.Reopened != 1 {
				t.Fatalf("under our hold = %+v", got)
			}
		})
	}
}

// Python asks again while the first release is still being worked. Audio that it brought back into
// a sealed epoch must not open the rest of that epoch.
func TestASecondReleaseOpensNothingTheFirstKeptClosed(t *testing.T) {
	const seal = `INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',3);`
	for name, setup := range map[string]string{
		"an estimated time": seal + goReceipt(2, true) + ";" + goReceipt(3, true) + ";" + goReceipt(4, true) +
			`; UPDATE session_chunks SET metadata=metadata||'{"untrusted_capture":true}' WHERE capture_start_s=1000`,
		"an epoch given to Python": seal + goReceipt(3, true) + ";" + goReceipt(4, true) +
			`; UPDATE session_chunks SET metadata=metadata||'{"engine_epoch":3}' WHERE capture_start_s=5000`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			admitRecording(t, f.Store, "owner", 5000, 40)
			f.expireThrough("owner", 6000)
			f.exec(setup)
			if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
				t.Fatalf("first = %+v", got)
			}
			if got := f.release("two", fullCover, false); got != (PaidRelease{State: "none"}) {
				t.Fatalf("second = %+v", got)
			}
			f.exec(`UPDATE session_chunks SET ready_at=statement_timestamp() WHERE state='pending'`)
			if leases, err := f.Claim(t.Context(), "gpu", 5, 120, time.Minute); err != nil || len(leases) != 1 {
				t.Fatalf("claimed %d: %v", len(leases), err)
			}
			if got := f.release("three", fullCover, false); got != (PaidRelease{State: "none"}) {
				t.Fatalf("while a worker has it = %+v", got)
			}
		})
	}
}

// An epoch that Go had not finished stays Go's while the audio reopened in it waits.
func TestReopenedAudioKeepsAnUnfinishedEpochOpen(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.exec(`UPDATE session_chunks SET capture_start_s=capture_start_s*20,capture_end_s=capture_start_s*20+14000`)
	f.expireThrough("owner", 40000)
	f.exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',9)`)
	if got := f.release("one", fullCover, false); got.Reopened != 2 || got.OverLimit != 1 {
		t.Fatalf("first = %+v", got)
	}
	f.exec(`UPDATE session_chunks SET state='failed',settled_at=now(),allowance_deadline=now() WHERE capture_start_s=60000`)
	if got := f.release("two", fullCover, false); got.Reopened != 1 {
		t.Fatalf("second = %+v", got)
	}
}

// Two phones of one account can record the same minutes in different rooms.
func TestAnotherPhonesAudioDoesNotCloseAnExpiredChunk(t *testing.T) {
	for name, tc := range map[string]struct {
		device string
		open   bool
	}{
		"another phone":    {"ios_99999999", true},
		"the same phone":   {iPhone, false},
		"an unknown phone": {"", false},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			admitRecording(t, f.Store, "owner", 1003, 37)
			f.expireThrough("owner", 2000)
			f.exec(`UPDATE session_chunks SET metadata=metadata||jsonb_build_object('client_device_id',$1::text) WHERE capture_start_s=1003`, tc.device)
			got := f.release("both expired", fullCover, true)
			if both := got.Reopened == 2; both != tc.open {
				t.Fatalf("both expired = %+v", got)
			}
			f.exec(`UPDATE session_chunks SET state='complete' WHERE capture_start_s=1003`)
			if got = f.release("one transcribed", fullCover, false); got.Reopened > 0 != tc.open {
				t.Fatalf("one transcribed = %+v", got)
			}
		})
	}
}
