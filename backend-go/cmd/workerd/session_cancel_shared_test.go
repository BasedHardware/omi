package main

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Audio that another upload brought too is not this request's to stop or erase.
func TestOwnerCancelLeavesAudioOfAnotherUpload(t *testing.T) {
	t.Run("already admitted", func(t *testing.T) {
		f, wire, alone := newUpload(t)
		both := f.mustSend(wire, 0, 60)
		for _, handle := range []string{alone, both} {
			if got := f.cancel(handle); !got.is(sessionstore.CancelBusy, false) || f.open() != 2 {
				t.Fatalf("%d open: %+v", f.open(), got)
			}
		}
		f.erase(noHold, nil)
		f.settle()
		f.publishAll()
		for _, handle := range []string{alone, both} {
			if got := f.cancel(handle); !got.is(sessionstore.CancelPublished, true, f.sid) || f.staged() != 2 {
				t.Fatalf("%d staged: %+v", f.staged(), got)
			}
		}
	})
	const receipt = `INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys)
		SELECT uid,repeat('c',64),1,$1,$2,ARRAY[chunk_key,repeat('d',64)] FROM session_chunks`
	other := "bp_go_" + strings.Repeat("b", 64)
	for name, tc := range map[string]struct{ committed, part, waits bool }{
		"with an original of its own": {committed: true, waits: true},
		"still arriving":              {part: true, waits: true},
		"abandoned":                   {},
	} {
		t.Run(name, func(t *testing.T) {
			f, _, handle := newUpload(t)
			f.exec(receipt, other, tc.committed)
			if tc.part {
				f.exec("INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) SELECT uid,content_id,epoch,repeat('d',64),'{}' FROM session_external_receipts")
			}
			got := f.cancel(handle)
			if waited := got.is(sessionstore.CancelBusy, false); waited != tc.waits || !waited && !got.is(sessionstore.CancelStopped, false) || f.open() == 1 != tc.waits {
				t.Fatalf("%d open: %+v", f.open(), got)
			}
			if f.count("SELECT count(*) FROM session_external_receipts WHERE cancelled") != 0 {
				t.Fatal("another upload's receipt was cancelled")
			}
		})
	}
}

// The original upload is erased with the piece, and nothing new joins either of them before that.
func TestOwnerCancelReportsTheErasureOfEveryCopy(t *testing.T) {
	f, wire, handle := newUpload(t)
	content := strings.Repeat("c", 64)
	original := session.OriginalKey(content, 1)
	f.exec(`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys)
		SELECT uid,$1,1,$2,true,ARRAY[chunk_key] FROM session_chunks`, content, handle)
	f.stagedObjects()[original] = []byte("both recordings")
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) || f.count("SELECT count(*) FROM session_external_receipts WHERE cancelled") != 1 {
		t.Fatalf("%+v", got)
	}
	f.publishAll()
	waits := func(staged int) {
		t.Helper()
		if code, _ := f.send(wire, 0, 60); code != http.StatusServiceUnavailable || f.staged() != staged {
			t.Fatalf("another upload before the erasure: %d, %d staged", code, f.staged())
		}
		if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
			t.Fatalf("%d staged: %+v", f.staged(), got)
		}
	}
	waits(2)
	// The piece goes and its original stays, as when the bucket stops answering in between.
	f.exec("UPDATE session_chunks SET staging_purge_at=now()-interval '1 second'")
	if _, err := f.privacy.Purge(t.Context(), sessionprivacy.Eraser{Begin: noHold, Remove: func(_ context.Context, _, key string) error {
		if key != string(original) {
			delete(f.stagedObjects(), session.IdempotencyKey(key))
			return nil
		}
		return sessionprivacy.ErrStorage
	}}); err != nil && !errors.Is(err, sessionprivacy.ErrStorage) {
		t.Fatal(err)
	}
	waits(f.staged())
	f.erase(noHold, nil)
	if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, true) || f.staged() != 0 {
		t.Fatalf("%d staged: %+v", f.staged(), got)
	}
	// Its owner deleted exactly this audio, so only the other recording of a larger upload is taken.
	if code, _ := f.send(wire, 0, 60); code != http.StatusOK || f.staged() != 1 || f.open() != 1 {
		t.Fatalf("another upload: %d, %d staged, %d open", code, f.staged(), f.open())
	}
	if got := f.cancel(handle); got.Outcome != sessionstore.CancelStopped {
		t.Fatalf("beside the other upload: %+v", got)
	}
}

// eraseStopped runs the cleanups that are due.
func (f *resendFixture) eraseStopped() {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET staging_purge_at=now()-interval '1 second' WHERE staging_purge_at IS NOT NULL")
	for range 4 {
		if _, err := f.privacy.Purge(f.t.Context(), sessionprivacy.Eraser{Begin: noHold, Remove: func(_ context.Context, _, key string) error {
			delete(f.objects.staged, session.IdempotencyKey(key))
			return nil
		}}); err != nil {
			f.t.Fatal(err)
		}
	}
}

func (f *resendFixture) cancel(handle string) cancelReply {
	f.t.Helper()
	return postCancel(f.t, sessionHTTP{queue: f.gpu.queue, store: f.gpu.store}, "owner", handle)
}

func (f *resendFixture) wantDeleted(handle string) {
	f.t.Helper()
	if got := f.cancel(handle); got.Outcome != sessionstore.CancelStopped {
		f.t.Fatalf("a deleted upload: %+v", got)
	}
	if status, again := f.status(handle); again || status.Status != "failed" || status.Reason != "owner_cancelled" {
		f.t.Fatalf("a deleted upload, again %t: %+v", again, status)
	}
}

// A recording that shared the deleted upload is sent again on its own, and gets its words. The deleted
// upload stays deleted, whatever becomes of that recording.
func TestOwnerCancelLetsAnotherUploadOfTheSameAudioIn(t *testing.T) {
	f := newResendFixture(t)
	both := f.mustSend(600, clipAt(handoverKeyStart), clipAt(5000)).Handle
	if f.reserved() != 20 {
		t.Fatalf("reserved %v", f.reserved())
	}
	if got := f.cancel(both); !got.is(sessionstore.CancelStopped, false) || f.reserved() != 0 {
		t.Fatalf("%+v, reserved %v", got, f.reserved())
	}
	f.wantDeleted(both)
	// The cleanup takes every copy of the audio, so a new one waits for it.
	if _, err := f.send(600, clipAt(5000)); !errors.Is(err, session.ErrPrivacyPending) || len(f.objects.staged) != 2 {
		t.Fatalf("before the cleanup: %v, %d staged", err, len(f.objects.staged))
	}
	f.eraseStopped()
	one := f.mustSend(600, clipAt(5000))
	if !one.Inserted || f.reserved() != 10 || f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND staging_purge_at IS NULL AND authorized_at IS NULL") != 1 {
		t.Fatalf("not taken: %+v, reserved %v", one, f.reserved())
	}
	f.wantDeleted(both)
	// The deleted upload itself never starts the audio again, also not beside the new one.
	if _, err := f.send(600, clipAt(handoverKeyStart), clipAt(5000)); !errors.Is(err, session.ErrDeleted) || f.reserved() != 10 {
		t.Fatalf("the deleted upload came back: %v, reserved %v", err, f.reserved())
	}
	if n := f.transcribe(); n != 1 || f.one("SELECT count(*) FROM session_chunks WHERE state='complete' AND capture_start_s=5000") != 1 {
		t.Fatalf("transcribed %d", n)
	}
	if status, _ := f.status(one.Handle); status.Failed != 0 || status.Reason != "" {
		t.Fatalf("new upload: %+v", status)
	}
	f.wantDeleted(both)
	// Deleting the new one as well still works, and remembers both.
	if got := f.cancel(one.Handle); !got.is(sessionstore.CancelStopped, false) || f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND result IS NULL") != 2 {
		t.Fatalf("%+v", got)
	}
	f.eraseStopped()
	for _, handle := range []string{both, one.Handle} {
		f.wantDeleted(handle)
	}
	// Its owner has now deleted exactly this audio, so no other upload brings it back.
	if again := f.mustSend(600, clipAt(5000), clipAt(9000)); f.one("SELECT count(*) FROM session_chunks WHERE state='pending'") != 1 || len(again.Chunks) != 2 {
		t.Fatalf("deleted audio came back: %+v", again)
	}
}

// Nothing that puts failed or waiting audio back to work finds a stopped upload.
func TestOwnerCancelOutlastsEveryRetry(t *testing.T) {
	upgrade := func(f *resendFixture) func() {
		return func() {
			now := time.Now().UTC()
			f.tenant(func(a queue.Admitting) error {
				_, err := f.gpu.store.ProcessHeld(f.t.Context(), a, "upgrade", sessionstore.AudioPlan{Plan: "unlimited", PaidUntil: now.Add(time.Hour).Unix(), Now: now})
				return err
			})
		}
	}
	for name, before := range map[string]func(*resendFixture) func(){
		"a late GPU failure": func(f *resendFixture) func() {
			f.mustSend(600, clipAt(handoverKeyStart))
			report := f.claimGPU(nil)
			return func() {
				if _, err := f.gpu.Settle(f.t.Context(), report); err != nil {
					f.t.Log("late report refused")
				}
			}
		},
		"a lost GPU worker": func(f *resendFixture) func() {
			f.mustSend(600, clipAt(handoverKeyStart))
			f.claimGPU(nil)
			return f.expire
		},
		"a lost vendor call": func(f *resendFixture) func() {
			f.gpu.store.Plans = nil // This upload brings no plan of its own.
			f.admitVendor(session.Modulate)
			f.loseVendor(session.Modulate)
			return f.expire
		},
		"a late vendor failure": func(f *resendFixture) func() {
			f.gpu.store.Plans = nil // This upload brings no plan of its own.
			f.admitVendor(session.Modulate)
			leases, err := f.gpu.claimVendor(f.t.Context(), session.Modulate)
			if err != nil || len(leases) != 1 {
				f.t.Fatalf("claim: %v %v", leases, err)
			}
			f.tenant(func(a queue.Admitting) error {
				_, err := f.gpu.store.Authorize(f.t.Context(), a, handoverKey(), leases[0].Reservation())
				return err
			})
			return func() {
				f.tenant(func(a queue.Admitting) error {
					again, err := f.gpu.store.FailVendor(f.t.Context(), a, leases[0], sessionstore.VendorUnresolved, true)
					if again || err != nil {
						f.t.Logf("again %t, refused %t", again, err != nil)
					}
					return nil
				})
			}
		},
		"an upgrade": func(f *resendFixture) func() {
			f.mustSend(0, clipAt(handoverKeyStart))
			return upgrade(f)
		},
		"an upgrade after the hold ran out": func(f *resendFixture) func() {
			f.mustSend(0, clipAt(handoverKeyStart))
			f.expireHolds()
			return upgrade(f)
		},
		"a recovery": func(f *resendFixture) func() {
			f.gpu.store.Plans = nil // Read from the store of the tests.
			f.failAsOldWorker(session.GPU)
			return func() { f.reopen(1) }
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			late := before(f)
			handle := handoverKey().UploadID()
			if got := f.cancel(handle); !got.is(sessionstore.CancelStopped, false) {
				t.Fatalf("%+v", got)
			}
			for range 2 { // Before the copies are erased, and after.
				late()
				if f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND result IS NULL AND metadata ? 'owner_cancelled'") != 1 || f.transcribe() != 0 ||
					f.vendor(session.Modulate, &countingVendor{}) || f.vendor(session.Soniox, &countingVendor{}) {
					t.Fatal("the upload is back at work")
				}
				f.wantDeleted(handle)
				f.eraseStopped()
			}
			if f.one("SELECT count(*) FROM session_chunks WHERE object_uri IS NOT NULL OR staging_purge_at IS NOT NULL") != 0 {
				t.Fatal("a copy is left")
			}
		})
	}
}

// A release that has already picked the audio finishes before the request looks at it.
func TestOwnerCancelWaitsForTheOwnersOtherWork(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(600, clipAt(handoverKeyStart)).Handle
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT FROM queue_tenants FOR NO KEY UPDATE"); err != nil {
		t.Fatal(err)
	}
	answer := make(chan cancelReply, 1)
	go func() { answer <- f.cancel(handle) }()
	select {
	case got := <-answer:
		t.Errorf("did not wait: %+v", got)
		answer <- got
	case <-time.After(300 * time.Millisecond):
	}
	if err = tx.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if got := <-answer; !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%+v", got)
	}
}

// Audio of a deleted upload goes to no vendor, also when a worker took it before.
func TestOwnerCancelClosesTheVendorPath(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(600, clipAt(handoverKeyStart)).Handle
	f.claimGPU(nil)
	check := func(key session.IdempotencyKey, handle string) (err error) {
		f.tenant(func(a queue.Admitting) error {
			err = f.gpu.store.CheckVendorDeletion(t.Context(), a, key, handle)
			return nil
		})
		return err
	}
	if err := errors.Join(check(handoverKey(), ""), check("", handle)); err != nil {
		t.Fatalf("before the request: %v", err)
	}
	if got := postCancel(t, sessionHTTP{queue: f.gpu.queue, store: f.gpu.store}, "owner", handle); !got.is(sessionstore.CancelStopped, false) {
		t.Fatalf("%+v", got)
	}
	if err := check(handoverKey(), ""); !errors.Is(err, session.ErrDeleted) {
		t.Fatalf("chunk: %v", err)
	}
	// Its status still answers, so that a recording which shared the upload is sent again.
	if err := check("", handle); err != nil {
		t.Fatalf("upload: %v", err)
	}
	// The worker may still be sending, so its copy goes when it must have stopped. It was sent, so it stays billed.
	if f.one("SELECT count(*) FROM session_chunks WHERE paid AND staging_purge_at>now() AND staging_purge_at<=now()+interval '15 minutes'") != 1 {
		t.Fatal("wrong bill or cleanup time")
	}
}
