package main

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"testing"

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

// The phone may send the audio again after both vendors failed. The chunk starts
// over with both sends, once, and is metered once.
func TestReuploadReopensAVendorFailedChunkOnce(t *testing.T) {
	for name, start := range map[string]func(*handoverFixture){
		"handed over": func(f *handoverFixture) { f.admit(); f.failGPU(new(6.0)) },
		"vendor":      func(f *handoverFixture) { f.admitVendor(session.Modulate) },
	} {
		for _, works := range []bool{true, false} {
			t.Run(name+"/"+strconv.FormatBool(works), func(t *testing.T) {
				f := newHandoverFixture(t)
				start(f)
				f.fail(session.Modulate, refusingVendor{})
				f.fail(session.Soniox, refusingVendor{})
				f.wantExhausted(session.Soniox, "unresolved")
				f.exec("UPDATE sessions SET empty_at=now()")
				objects := &restagedObjects{}
				if !f.reupload(objects).Inserted || objects.staged != 1 {
					t.Fatalf("not reopened: staged %d", objects.staged)
				}
				f.want(session.Pending, session.Modulate)
				f.fail(session.Modulate, refusingVendor{})
				if works {
					f.vendor(session.Soniox, &countingVendor{words: heardWords()})
					f.want(session.Complete, session.Soniox)
					f.wantPaidCalls(1)
				} else {
					f.fail(session.Soniox, refusingVendor{})
					f.wantExhausted(session.Soniox, "unresolved")
					f.wantPaidCalls(0)
				}
				if f.reupload(objects).Inserted || objects.staged != 1 {
					t.Fatalf("reopened twice: staged %d", objects.staged)
				}
			})
		}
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
