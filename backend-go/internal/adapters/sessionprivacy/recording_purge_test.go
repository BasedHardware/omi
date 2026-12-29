package sessionprivacy

import (
	"context"
	"slices"
	"testing"
	"time"
)

func TestPurgeWithRecordingShadowOff(t *testing.T) {
	t.Setenv("GO_RECORDING_SHADOW", "false")
	for name, ddl := range map[string]string{
		"before 028":    "DROP TABLE recordings, recording_facts_applied",
		"rows only":     "DROP TABLE recording_facts_applied",
		"receipts only": "DROP TABLE recordings",
		"installed":     "",
	} {
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			exec := func(query string) {
				t.Helper()
				if _, err := s.pool.Exec(ctx, query); err != nil {
					t.Fatal(err)
				}
			}
			if ddl != "" {
				exec(ddl)
			}
			exec(`INSERT INTO queue_tenants(uid) VALUES ('owner');
    INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','conv',1,2);
    INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,ready_at,object_uri,object_generation)
     VALUES ('owner','chunk','s',1,2,'pending','infinity','gs://fixture/session-held/owners/hash/chunk/audio',8)`)
			var removed []string
			erase := noHold(func(_ context.Context, uid, key string) error {
				removed = append(removed, uid+"/"+key)
				return nil
			})
			purge := func() {
				t.Helper()
				for range 2 {
					if worked, err := s.Purge(ctx, erase); !worked || err != nil {
						t.Fatalf("purge: %t %v", worked, err)
					}
				}
			}
			if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
				t.Fatal(err)
			}
			purge()
			assertPurgeRows(t, s, 0)
			if err := s.Apply(ctx, Notice{UID: "owner", Revision: time.Unix(1234, 0), Deleting: true, Refused: true}); err != nil {
				t.Fatal(err)
			}
			purge()
			if !slices.Equal(removed, []string{"owner/chunk", "owner/"}) {
				t.Fatalf("purge prefixes: %v", removed)
			}
		})
	}
}

func TestRecordingOnlyPurgeKeepsKnownBounds(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner');
        INSERT INTO recordings(uid,span_id,origin_id,conversation_id,capture_start_s,capture_end_s,engine,state,observed_at)
        VALUES ('owner','a','origin','gone',10,12,'python','silent',now()),
               ('owner','b','origin','gone',12,14,'python','silent',now())`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "gone"); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if worked, err := s.Purge(ctx, noHold(func(context.Context, string, string) error { return nil })); !worked || err != nil {
			t.Fatalf("purge: %t %v", worked, err)
		}
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	if err := CheckRecordingParts(ctx, tx, "owner", []Capture{{Start: 15, End: 16}}); err != nil {
		t.Fatal(err)
	}
	if err := CheckRecordingParts(ctx, tx, "owner", []Capture{{Start: 13, End: 13.5}}); err == nil {
		t.Fatal("accepted erased audio")
	}
}
