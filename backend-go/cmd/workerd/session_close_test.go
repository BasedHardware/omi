package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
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
		name, target    string
		remove          bool
		adjacent, purge string
	}{
		{name: "device purge standalone", purge: "standalone"}, {name: "named purge standalone", target: "recording", purge: "standalone"},
		{name: "device purge original", purge: "original"}, {name: "named purge original", target: "recording", purge: "original"},
		{name: "purge original with edits", purge: "edited"},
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
			if tc.purge != "" {
				f.purgeLostBinding(tc.purge, key)
				return
			}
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

func (f *recordFixture) purgeLostBinding(which string, key session.IdempotencyKey) {
	t, ctx := f.t, f.t.Context()
	refs := f.db.Raw.Collection("users").Doc(f.uid).Collection("conversations")
	dst := refs.Doc(f.sid)
	snap, err := dst.Get(ctx)
	if err != nil || snap.Data()["status"] != "processing" || f.count("SELECT count(*) FROM sessions WHERE live AND conversation_id='recording' AND flushed=0") != 1 || f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL") != 1 {
		t.Fatalf("missing ambiguous binding: %v", err)
	}
	id := "recording"
	if which == "standalone" {
		id = f.sid
	}
	if which == "edited" {
		fields := snap.Data()
		fields["has_content"] = true
		if _, err = dst.Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	if _, err = refs.Doc(id).Delete(ctx); err != nil {
		t.Fatal(err)
	}
	if err = f.privacy.EnqueueConversation(ctx, f.uid, id); err != nil {
		t.Fatal(err)
	}
	now := time.Now().Add(time.Hour)
	if refused, e := f.privacy.PublicationRefused(ctx, f.uid, f.sid); e != nil || !refused {
		t.Errorf("publication recheck missed purge: %v", e)
	}
	if page, _, e := f.privacy.PublicationPage(ctx, now, sessionprivacy.PublicationCursor{}); e != nil || len(page) != 0 {
		t.Errorf("worker offered purging session: %v %v", page, e)
	}
	if targets, e := f.store.PublicationTargets(ctx, now, 1); e != nil || len(targets) != 0 {
		t.Errorf("replay offered purging session: %v %v", targets, e)
	}
	// A publisher may have passed the scope recheck before enqueue.
	f.scope(func(a queue.Admitting) error { return f.store.Publish(ctx, a, f.sid, now, f.runtime.records.writer) })
	removed := 0
	remove := func(_ context.Context, uid, chunk string) error {
		if uid != f.uid || chunk != string(key) {
			t.Fatalf("wrong staging removal: %q/%q", uid, chunk)
		}
		removed++
		return nil
	}
	// Lose one cleanup reply as well. The purge must remain pending until
	// the second attempt confirms the placeholder is gone.
	attempts := 0
	discard := f.privacy.DiscardRebind
	f.privacy.DiscardRebind = func(ctx context.Context, uid, id string) error {
		attempts++
		if e := discard(ctx, uid, id); e != nil {
			return e
		}
		if attempts == 1 {
			return context.DeadlineExceeded
		}
		return nil
	}
	purger := sessionPurger{queue: f.queue, docs: f.db.Store}
	for i := range 4 {
		if _, err = f.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=clock_timestamp()"); err != nil {
			t.Fatal(err)
		}
		_, err = f.privacy.Purge(ctx, remove, purger.verifyDeleted)
		if i == 0 && f.count("SELECT count(*) FROM session_privacy_purges WHERE inferred") != 0 {
			t.Fatal("fencing one conversation inferred deletion of the other")
		}
		if errors.Is(err, context.DeadlineExceeded) && attempts == 1 {
			if f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NULL") != 1 {
				t.Fatal("finished before placeholder cleanup acknowledged")
			}
		} else if err != nil {
			t.Fatal(err)
		}
	}
	if which != "standalone" && attempts != 2 {
		t.Fatalf("cleanup attempts: %d", attempts)
	}
	if removed != 1 || f.count("SELECT count(*) FROM sessions") != 0 || f.count("SELECT count(*) FROM session_chunks") != 0 || f.count("SELECT count(*) FROM session_privacy_purges WHERE finished_at IS NOT NULL AND capture_start_s IS NOT NULL AND capture_end_s IS NOT NULL") != 1 {
		t.Errorf("incomplete purge: removals=%d sessions=%d text=%d", removed, f.count("SELECT count(*) FROM sessions"), f.count("SELECT count(*) FROM session_chunks WHERE result IS NOT NULL"))
	}
	after, err := dst.Get(ctx)
	if which == "edited" {
		if err != nil || after.Data()["has_content"] != true {
			t.Fatalf("lost edited placeholder: %v", err)
		}
	} else if status.Code(err) != codes.NotFound {
		t.Errorf("orphaned processing placeholder: %v", err)
	}
	if which == "standalone" {
		if native, e := refs.Doc("recording").Get(ctx); e != nil || native.Data()["sync_content_revision"] != int64(3) {
			t.Fatalf("original changed: %v", e)
		}
	}
}
