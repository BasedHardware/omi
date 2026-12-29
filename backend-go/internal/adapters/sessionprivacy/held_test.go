package sessionprivacy

import (
	"context"
	"testing"
)

func TestHeldLifecycle(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	exec := func(q string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, q); err != nil {
			t.Fatal(err)
		}
	}
	exec(`INSERT INTO queue_tenants(uid) VALUES('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES('owner','s','c',1,2),('owner','other','sibling',3,4);
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,ready_at,object_uri,object_generation,capture_start_s,capture_end_s)
 VALUES('owner','s','a','pending','infinity','gs://fixture/session-held/owners/hash/a/audio',8,1,2),
 ('owner','other','b','pending','infinity','gs://fixture/session-held/owners/hash/b/audio',9,3,4)`)
	held, gate := false, false
	calls := 0
	e := noHold(func(_ context.Context, uid, key string) error {
		if uid != "owner" || key != "b" {
			t.Fatal("wrong conversation", key)
		}
		return nil
	})
	e.Begin = func(context.Context, string) (bool, func(context.Context) error, error) {
		gate = !held
		return held, func(context.Context) error { gate = false; return nil }, nil
	}
	pass := func(paused bool, want int) {
		t.Helper()
		err := s.PurgeHeld(ctx, &HeldCursor{}, e, paused, func(_ context.Context, uid, key string, _ func() bool) (bool, error) {
			if !gate || uid != "owner" || key != "a" {
				t.Fatal("ungated or wrong copy", uid, key)
			}
			calls++
			return true, nil
		})
		if err != nil || gate || calls != want {
			t.Fatalf("gate=%v calls=%d err=%v", gate, calls, err)
		}
	}
	pass(false, 0)
	if err := s.EnqueueConversation(ctx, "owner", "sibling"); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if worked, err := s.Purge(ctx, e); !worked || err != nil {
			t.Fatal(worked, err)
		}
	}
	var survivor string
	if err := s.pool.QueryRow(ctx, "SELECT string_agg(chunk_key,',') FROM session_chunks").Scan(&survivor); err != nil || survivor != "a" {
		t.Fatal(survivor, err)
	}
	exec("UPDATE session_chunks SET state='complete',result='{}',result_revision=2; UPDATE sessions SET revision=1,flushed=1")
	pass(false, 0)
	exec("UPDATE session_chunks SET audio_state='saved'")
	pass(false, 0)
	exec("UPDATE sessions SET revision=2,flushed=2")
	held = true
	pass(false, 0)
	held = false
	pass(true, 0)
	pass(false, 1)
	pass(false, 1)
	exec(`UPDATE session_chunks SET object_uri='gs://fixture/staged',object_generation=7,metadata=jsonb_build_object('coldline_intent',now()-interval '2 minutes')`)
	pass(false, 2)
	var kept bool
	if err := s.pool.QueryRow(ctx, "SELECT object_generation=7 AND NOT metadata ? 'coldline_intent' FROM session_chunks").Scan(&kept); err != nil || !kept {
		t.Fatal("lost staging", err)
	}
}
