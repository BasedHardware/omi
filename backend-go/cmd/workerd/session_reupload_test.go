package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// restagedObjects stages a new generation per upload, as intake's create-only store would after a delete.
type restagedObjects struct{ staged int }

func (m *restagedObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, _ []byte) (session.ObjectRef, error) {
	m.staged++
	return session.ObjectRef{URI: handoverURI(a.Tenant(), key), Generation: int64(7 + m.staged)}, nil
}
func (*restagedObjects) Open(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) ([]byte, error) {
	return nil, errors.New("unused")
}
func (*restagedObjects) Delete(context.Context, queue.Admitting, session.IdempotencyKey, session.ObjectRef) error {
	return nil
}

// reupload sends the same audio again through intake, on the GPU route as the phone's retry is routed.
func (f *handoverFixture) reupload(objects *restagedObjects) session.UploadReceipt {
	f.t.Helper()
	intake := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: objects}
	receipt, err := intake.AdmitUpload(f.t.Context(), "owner", []session.Audio{{Bytes: []byte("clip"),
		CaptureStart: handoverKeyStart, Duration: 10, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":1}`)}},
		session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		f.t.Fatal(err)
	}
	return receipt
}

func TestReuploadReopensAGPUFailedChunk(t *testing.T) {
	f := newHandoverFixture(t)
	// A row the old worker failed: no words, its audio deleted, its session discarded as empty.
	f.gpu.store.SecondTranscriber = false
	f.admit()
	f.failGPU(new(6.0))
	f.exec("UPDATE sessions SET empty_at=now(),initialize_started_at=now()")
	f.gpu.store.SecondTranscriber = true
	handle := handoverKey().UploadID()
	withheld := func() bool {
		var out bool
		f.tenant(func(a queue.Admitting) error {
			var err error
			out, err = f.gpu.store.ReopenableUpload(t.Context(), a, handle)
			return err
		})
		return out
	}
	if !withheld() {
		t.Fatal("failed receipt still offered")
	}
	objects := &restagedObjects{}
	receipt := f.reupload(objects)
	row := f.want(session.Pending, session.Modulate)
	var discarded bool
	if err := f.pool.QueryRow(t.Context(), "SELECT empty_at IS NOT NULL OR initialize_started_at IS NOT NULL FROM sessions").Scan(&discarded); err != nil {
		t.Fatal(err)
	}
	if !receipt.Inserted || receipt.Handle != handle || row.Object.Generation != 8 || discarded || withheld() {
		t.Fatalf("reopen: %+v %+v discarded %t", receipt, row.Object, discarded)
	}
	vendor := &countingVendor{words: heardWords()}
	f.vendor(session.Modulate, vendor)
	f.want(session.Complete, session.Modulate)
	// A handed-over chunk is never reopened, so a third upload sends nothing.
	if f.reupload(objects).Inserted || objects.staged != 1 || vendor.sends != 1 {
		t.Fatalf("completed chunk reopened: staged %d", objects.staged)
	}
}

func TestReuploadKeepsOtherFailuresClosed(t *testing.T) {
	for name, fail := range map[string]string{
		"cancelled": "UPDATE sessions SET deleted_at=now()",
		"erased":    "UPDATE session_chunks SET settled_at=now(),paid=true",
		"allowance": "UPDATE session_chunks SET settled_at=now()",
		"vendor":    `UPDATE session_chunks SET route='modulate',settled_at=now(),metadata='{"gpu_handover":[{"start":0,"end":6}]}'`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.gpu.store.SecondTranscriber = false
			f.admit()
			f.failGPU(new(6.0))
			f.gpu.store.SecondTranscriber = true
			f.exec(fail)
			objects := &restagedObjects{}
			if f.reupload(objects).Inserted || objects.staged != 0 {
				t.Fatalf("reopened after %s: staged %d", name, objects.staged)
			}
			var state string
			if err := f.pool.QueryRow(t.Context(), "SELECT state FROM session_chunks").Scan(&state); err != nil || state != "failed" {
				t.Fatalf("state %s %v", state, err)
			}
		})
	}
}

// holdOwner sets whether the owner is out of minutes, which holds GPU audio at admission.
func (f *handoverFixture) holdOwner(held bool) {
	f.t.Helper()
	f.exec("INSERT INTO queue_tenants(uid) VALUES ('owner') ON CONFLICT DO NOTHING")
	if held {
		f.exec("UPDATE queue_tenants SET entitlement_check_at=now() WHERE uid='owner'")
	} else {
		f.exec("UPDATE queue_tenants SET entitlement_check_at=NULL WHERE uid='owner'")
	}
}

// expireHold runs the hold's deadline out and lets a claim's expiry fail it.
func (f *handoverFixture) expireHold() {
	f.t.Helper()
	f.exec("UPDATE session_chunks SET allowance_deadline=now()-interval '1 second'")
	if _, err := f.gpu.store.ClaimGPU(f.t.Context(), 1, 1, 7200, time.Minute, 3); err != nil {
		f.t.Fatal(err)
	}
	f.want(session.Failed, session.GPU)
}

func (f *handoverFixture) withheld() bool {
	f.t.Helper()
	var out bool
	f.tenant(func(a queue.Admitting) error {
		var err error
		out, err = f.gpu.store.ReopenableUpload(f.t.Context(), a, handoverKey().UploadID())
		return err
	})
	return out
}

type holdRow struct {
	held, deadline, settled bool
}

func (f *handoverFixture) hold() holdRow {
	f.t.Helper()
	var h holdRow
	if err := f.pool.QueryRow(f.t.Context(), `SELECT ready_at='infinity',COALESCE(allowance_deadline>now()+interval '5 days',false),settled_at IS NOT NULL
		FROM session_chunks`).Scan(&h.held, &h.deadline, &h.settled); err != nil {
		f.t.Fatal(err)
	}
	return h
}

func TestResendReopensAnExpiredHold(t *testing.T) {
	for _, minutes := range []bool{false, true} {
		t.Run(map[bool]string{false: "still out of minutes", true: "has minutes"}[minutes], func(t *testing.T) {
			f := newHandoverFixture(t)
			f.holdOwner(true)
			f.admit()
			if h := f.hold(); !h.held || !h.deadline {
				t.Fatalf("admission did not hold: %+v", h)
			}
			f.expireHold()
			if !f.withheld() {
				t.Fatal("expired receipt still offered")
			}
			f.holdOwner(!minutes)
			objects := &restagedObjects{}
			receipt := f.reupload(objects)
			row := f.want(session.Pending, session.GPU)
			if !receipt.Inserted || row.Object.Generation != 8 || f.withheld() {
				t.Fatalf("reopen: %+v %+v", receipt, row.Object)
			}
			h := f.hold()
			if h.settled || h.held != !minutes || h.deadline != !minutes {
				t.Fatalf("allowance not checked again: %+v", h)
			}
			// A duplicate retry of the same audio changes nothing.
			if f.reupload(objects).Inserted || objects.staged != 1 {
				t.Fatalf("duplicate retry staged %d", objects.staged)
			}
			leases, err := f.gpu.store.ClaimGPU(t.Context(), 1, 1, 7200, time.Minute, 3)
			if err != nil || len(leases) != map[bool]int{false: 0, true: 1}[minutes] {
				t.Fatalf("claim %v %v", leases, err)
			}
		})
	}
}

func TestResendKeepsOtherHeldFailuresClosed(t *testing.T) {
	for name, fail := range map[string]func(*handoverFixture){
		"deleted after expiry": func(f *handoverFixture) {
			f.expireHold()
			f.exec("UPDATE sessions SET deleted_at=now()")
		},
		"failed before deadline": func(f *handoverFixture) {
			f.exec("UPDATE session_chunks SET state='failed',settled_at=now()")
		},
		"kill switch": func(f *handoverFixture) {
			f.expireHold()
			f.gpu.store.DisableExpiredHoldReupload = true
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.holdOwner(true)
			f.admit()
			fail(f)
			f.holdOwner(false)
			objects := &restagedObjects{}
			if f.withheld() || f.reupload(objects).Inserted || objects.staged != 0 {
				t.Fatalf("reopened after %s: staged %d", name, objects.staged)
			}
			f.want(session.Failed, session.GPU)
		})
	}
}

// reusedObjects finds the failed chunk's own staged object, as the create-only
// store does while the old audio is still kept, and refreshes it in place.
type reusedObjects struct {
	restagedObjects
	old, fresh int64
	refreshed  int
}

func (m *reusedObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, _ []byte) (session.ObjectRef, error) {
	return session.ObjectRef{URI: handoverURI(a.Tenant(), key), Generation: m.old}, nil
}

func (m *reusedObjects) Refresh(_ context.Context, _ queue.Admitting, _ session.IdempotencyKey, ref session.ObjectRef, _ []byte) (session.ObjectRef, error) {
	if ref.Generation != m.old {
		return session.ObjectRef{}, errors.New("refreshed the wrong generation")
	}
	m.refreshed++
	return session.ObjectRef{URI: ref.URI, Generation: m.fresh}, nil
}

// A resend that finds the old staged audio still holds for six days from now,
// not from when that audio was first staged.
func TestResendWithTheOldStagedAudioGetsAFreshHold(t *testing.T) {
	f := newHandoverFixture(t)
	f.holdOwner(true)
	f.admit()
	old := time.Now().Add(-7 * 24 * time.Hour).UnixMicro()
	f.exec(fmt.Sprintf("UPDATE session_chunks SET object_generation=%d", old))
	f.expireHold()
	objects := &reusedObjects{old: old, fresh: time.Now().UnixMicro()}
	intake := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: objects}
	receipt, err := intake.AdmitUpload(t.Context(), "owner", []session.Audio{{Bytes: []byte("clip"),
		CaptureStart: handoverKeyStart, Duration: 10, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":1}`)}},
		session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		t.Fatal(err)
	}
	row := f.want(session.Pending, session.GPU)
	if !receipt.Inserted || objects.refreshed != 1 || row.Object.Generation != objects.fresh {
		t.Fatalf("reopen: %+v refreshed %d object %+v", receipt, objects.refreshed, row.Object)
	}
	if h := f.hold(); !h.held || !h.deadline {
		t.Fatalf("hold counted from the old audio: %+v", h)
	}
}
