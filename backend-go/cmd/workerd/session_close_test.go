package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Lose the result between committing the new binding and recording it in SQL.
type lostRebind struct{ batchconv.SessionWriter }

func (w lostRebind) Recover(ctx context.Context, a queue.Admitting, row session.Session) (session.Conversation, error) {
	target, err := w.SessionWriter.Recover(ctx, a, row)
	if err == nil {
		return target, context.DeadlineExceeded
	}
	return target, err
}

func TestSessionClosesDuringRecognition(t *testing.T) {
	for _, tc := range []struct {
		name, target string
		remove       bool
		adjacent     string
	}{
		{name: "named", target: "recording"}, {name: "device"}, {name: "deleted before recovery", target: "recording", remove: true},
		{name: "device before move", adjacent: "before"}, {name: "device after move", adjacent: "after"},
		{name: "device after deletion", remove: true}, {name: "native after move", adjacent: "native"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := openRecordFixture(t, nil)
			ctx := t.Context()
			ref := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
			native := ref.Doc("recording")
			initial, err := native.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			fields := initial.Data()
			fields["recording"], fields["client_device_id"], fields["is_locked"] = true, "ios_01234567", true
			if _, err = native.Set(ctx, fields); err != nil {
				t.Fatal(err)
			}
			meta, err := json.Marshal(session.Metadata{ConversationID: tc.target, ClientDeviceID: "ios_01234567"})
			if err != nil {
				t.Fatal(err)
			}
			const start = recordCapture + 1
			key := session.Key(f.uid, start, sha256.Sum256([]byte("sync")))
			input := session.Chunk{UID: f.uid, Key: key, CaptureStart: start, CaptureEnd: start + 6, State: session.Pending, Route: session.GPU,
				Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}, Metadata: meta}
			f.scope(func(a queue.Admitting) error {
				chunk, _, admitErr := f.store.Admit(ctx, a, input)
				f.sid = chunk.SessionID
				return admitErr
			})
			publish := func(a queue.Admitting, w session.ConversationWriter) error {
				return f.store.Publish(ctx, a, f.sid, time.Now().Add(time.Hour), w)
			}
			run := func() { f.scope(func(a queue.Admitting) error { return publish(a, f.runtime.writer) }) }
			run()
			bound, err := native.Get(ctx)
			if err != nil || bound.Data()["sync_batch_session_id"] != f.sid {
				t.Fatalf("provisional binding: %v", err)
			}
			fields = bound.Data()
			fields["record_audio_closed"] = true
			if _, err = native.Set(ctx, fields); err != nil {
				t.Fatal(err)
			}
			f.settle()
			run()
			if state := f.state(); !state.dirty || state.flushed != 0 {
				t.Fatalf("premature publication: %+v", state)
			}
			adjacent := func(deleted bool) {
				t.Helper()
				next := input
				next.CaptureStart, next.CaptureEnd = start+6, start+12
				next.Key = session.Key(f.uid, next.CaptureStart, sha256.Sum256([]byte("next")))
				f.scope(func(a queue.Admitting) error {
					chunk, added, admitErr := f.store.Admit(ctx, a, next)
					if deleted {
						if !errors.Is(admitErr, session.ErrDeleted) {
							t.Fatalf("lost tombstone: %v %v", chunk.SessionID, admitErr)
						}
					} else if admitErr != nil || !added || chunk.SessionID != f.sid {
						t.Fatalf("adjacent chunk got %q, want %q: %v", chunk.SessionID, f.sid, admitErr)
					}
					return nil
				})
			}
			if tc.adjacent == "before" {
				adjacent(false)
			}
			if tc.remove {
				if _, err = native.Delete(ctx); err != nil {
					t.Fatal(err)
				}
				run()
				var deleted bool
				if err = f.pool.QueryRow(ctx, "SELECT deleted_at IS NOT NULL FROM sessions WHERE uid=$1 AND session_id=$2", f.uid, f.sid).Scan(&deleted); err != nil || !deleted {
					t.Fatalf("deleted binding: %v %v", deleted, err)
				}
				if tc.target == "" {
					adjacent(true)
				}
				return
			}
			f.scope(func(a queue.Admitting) error {
				if lost := publish(a, lostRebind{f.runtime.writer}); !errors.Is(lost, context.DeadlineExceeded) {
					t.Fatalf("missed interruption: %v", lost)
				}
				status, statusErr := f.store.Status(ctx, a, key.UploadID())
				if statusErr != nil || status.Processed != 0 {
					t.Fatalf("premature receipt: %+v %v", status, statusErr)
				}
				return nil
			})
			run()
			if tc.adjacent == "after" {
				adjacent(false)
			}
			if tc.adjacent == "before" || tc.adjacent == "after" {
				f.settle()
				run()
				if st := f.state(); st.flushed != 2 || st.dirty {
					t.Fatalf("adjacent not published: %+v", st)
				}
				dst, getErr := ref.Doc(f.sid).Get(ctx)
				if getErr != nil || dst.Data()["finished_at"] != time.Unix(start+12, 0).UTC() {
					t.Fatalf("wrong standalone interval: %v", getErr)
				}
				return
			}
			run()
			run()
			if tc.adjacent == "native" {
				if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
					t.Fatalf("native admission after move: %d", code)
				}
				return
			}
			after, err := native.Get(ctx)
			if err != nil || after.Data()["finished_at"] != fields["finished_at"] || after.Data()["sync_batch_session_id"] != nil || after.Data()["sync_content_revision"] != fields["sync_content_revision"] {
				t.Fatalf("changed native recording: %v", err)
			}
			dst, err := ref.Doc(f.sid).Get(ctx)
			if err != nil || dst.Data()["is_locked"] != true || dst.Data()["finished_at"] != time.Unix(start+6, 0).UTC() || dst.Data()["sync_content_revision"] != int64(1) {
				t.Fatalf("standalone: %v %v", dst, err)
			}
			f.scope(func(a queue.Admitting) error {
				if replay, added, admitErr := f.store.Admit(ctx, a, input); admitErr != nil || added || replay.SessionID != f.sid {
					t.Fatalf("duplicate admission: %v %v", added, admitErr)
				}
				status, statusErr := f.store.Status(ctx, a, key.UploadID())
				if statusErr != nil || status.Successful != 1 || status.Result == nil || len(status.Result.New) != 1 || status.Result.New[0] != f.sid {
					t.Fatalf("wrong destination: %+v %v", status, statusErr)
				}
				return nil
			})
			var paid int
			if err = f.pool.QueryRow(ctx, "SELECT paid_calls FROM owner_usage WHERE uid=$1", f.uid).Scan(&paid); err != nil || paid != 1 {
				t.Fatalf("usage: %d %v", paid, err)
			}
		})
	}
}
