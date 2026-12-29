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
	pass := func(want int) {
		t.Helper()
		err := s.PurgeHeld(ctx, &HeldCursor{}, e, func(_ context.Context, uid, key string, _ func() bool) (bool, error) {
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
	pass(0)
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
	pass(0)
	exec("UPDATE session_chunks SET audio_state='saved'")
	pass(0)
	exec("UPDATE sessions SET revision=2,flushed=2")
	held = true
	pass(0)
	held = false
	pass(1)
	pass(1)
	exec(`UPDATE session_chunks SET object_uri='gs://fixture/staged',object_generation=7,metadata=jsonb_build_object('coldline_intent',now()-interval '2 minutes')`)
	pass(2)
	var kept bool
	if err := s.pool.QueryRow(ctx, "SELECT object_generation=7 AND NOT metadata ? 'coldline_intent' FROM session_chunks").Scan(&kept); err != nil || !kept {
		t.Fatal("lost staging", err)
	}
}

func TestHeldTerminalCopies(t *testing.T) {
	for _, tc := range []struct {
		name, update string
		retire       bool
	}{
		{"duplicate", `allowance_deadline=now()-interval '1 minute',metadata='{"already_recorded":2}'`, true},
		{"no_words", `state='complete',audio_state='no_words'`, true},
		{"terminal", `route='modulate',metadata='{"failure_reason":"invalid"}'`, true},
		{"gpu_retry", `route='gpu',settled_at=NULL`, false},
		{"expired_allowance", `allowance_deadline=now()-interval '1 minute',metadata='{"already_recorded":0}'`, false},
		{"scheduled_retry", `metadata='{"vendor_resend":"error","second_error_due":true}'`, false},
		{"interrupted", `route='modulate',reservation='r',reserved_at=now(),authorized_at=now()`, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			_, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES('owner','s','c',1,2);
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,ready_at,settled_at,object_uri,object_generation,capture_start_s,capture_end_s)
 VALUES('owner','s','a','failed',now(),now(),'gs://fixture/session-held/owners/hash/a/audio',8,1,2);
 UPDATE session_chunks SET `+tc.update)
			if err != nil {
				t.Fatal(err)
			}
			calls := 0
			e := noHold(nil)
			for _, held := range []bool{true, false, false} {
				e.Begin = func(context.Context, string) (bool, func(context.Context) error, error) {
					return held, func(context.Context) error { return nil }, nil
				}
				err = s.PurgeHeld(ctx, &HeldCursor{}, e, func(_ context.Context, uid, key string, _ func() bool) (bool, error) {
					if uid != "owner" || key != "a" {
						t.Fatal(uid, key)
					}
					calls++
					return true, nil
				})
				if err != nil {
					t.Fatal(err)
				}
				var cleared, kept bool
				err = s.pool.QueryRow(ctx, `SELECT object_uri IS NULL AND object_generation IS NULL,
 COALESCE(object_uri='gs://fixture/session-held/owners/hash/a/audio' AND object_generation=8,false) FROM session_chunks`).Scan(&cleared, &kept)
				want := tc.retire && !held
				if err != nil || cleared != want || kept == want || calls > 1 || (calls == 1) != want {
					t.Fatalf("hold=%v calls=%d cleared=%v kept=%v err=%v", held, calls, cleared, kept, err)
				}
			}
		})
	}
}
