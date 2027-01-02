package sessionstore

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type retryCounter struct{ sends atomic.Int32 }

func (c *retryCounter) RecordingState(context.Context, queue.Admitting, session.Session, string) error {
	c.sends.Add(1)
	return nil
}

func TestOwnerRetried(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	ctx := t.Context()
	f.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) { return false, nil }
	f.exec(`INSERT INTO queue_tenants(uid) VALUES('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,empty_at) VALUES('owner','s','c',1,2,now());
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,route,object_uri,object_generation,capture_start_s,capture_end_s)
 VALUES('owner','s','key','failed','modulate','gs://fixture/audio',8,1,2);
 INSERT INTO recordings(uid,span_id,origin_id,conversation_id,session_id,engine,state,reason,observed_at)
 VALUES('owner','c','c','c','s','go','failed','processing_failed',now())`)
	card := func(deleted, hold bool) {
		if _, err := f.docs.Raw.Doc("users/owner/conversations/c").Set(ctx, map[string]any{"deleted": deleted, "legal_hold": hold, "go_recording_session": "s"}); err != nil {
			t.Fatal(err)
		}
	}
	w := new(retryCounter)
	retry := func(limit float64) error {
		s := New(f.pool, f.queue)
		s.Plans, s.Copies, s.ReadDeletion = f.Plans, f.Copies, f.ReadDeletion
		return f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error { return s.OwnerRetried(ctx, sc.Admitting(), "c", limit, w) })
	}
	card(true, false)
	if err := retry(1); !errors.Is(err, session.ErrDeleted) {
		t.Fatal(err)
	}
	card(false, true)
	if err := retry(1); !errors.Is(err, session.ErrDeleted) {
		t.Fatal(err)
	}
	card(false, false)
	f.bucket.changed["key"] = 9
	if err := retry(1); !errors.Is(err, ErrRetryRefused) {
		t.Fatal(err)
	}
	delete(f.bucket.changed, "key")
	f.exec("UPDATE session_chunks SET received_at=now()-interval '21 days'")
	if err := retry(1); !errors.Is(err, ErrRetryRefused) {
		t.Fatal(err)
	}
	f.exec("UPDATE session_chunks SET received_at=now()")
	var wg sync.WaitGroup
	for range 10 {
		wg.Go(func() {
			if err := retry(1); err != nil {
				t.Error(err)
			}
		})
	}
	wg.Wait()
	if w.sends.Load() != 1 || f.one("SELECT count(*) FROM session_chunks WHERE state='pending'") != 1 {
		t.Fatal("not one grant")
	}
	fail := func() {
		f.exec(`UPDATE recordings SET state='failed',reason='failed',deadline_at=NULL;UPDATE session_chunks SET state='failed';UPDATE sessions SET empty_at=now()`)
	}
	fail()
	if err := retry(1); !errors.Is(err, ErrRetryCap) {
		t.Fatal("restart budget", err)
	}
	if err := retry(3); err != nil {
		t.Fatal(err)
	}
	fail()
	if err := retry(3); !errors.Is(err, ErrRetryCap) {
		t.Fatal("third", err)
	}
	if w.sends.Load() != 2 {
		t.Fatal("unexpected sends")
	}
}
