package sessionstore

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A batch never waits for a publication or a saver, and never undoes what one of them commits.
func TestPruneChunksSkipsLockedRows(t *testing.T) {
	f := newRetentionFixture(t)
	ctx := t.Context()
	for _, uid := range []string{"free", "session locked", "chunk locked"} {
		f.settled(uid, 2, 100*retentionDay)
	}
	tx := f.hold()
	var err error
	for _, sql := range []string{"SELECT FROM sessions WHERE uid='session locked' FOR UPDATE",
		"SELECT FROM session_chunks WHERE uid='chunk locked' AND chunk_key='piece1' FOR UPDATE"} {
		if _, err = tx.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	// A batch that waited for one of these locks would fail on its timeout.
	policy := retentionPolicy()
	policy.StatementTimeout = 2 * time.Second
	total, _ := f.walk(policy)
	if total.Eligible != 6 || total.Deleted != 3 {
		t.Errorf("%+v", total)
	}
	if f.left("free") != 0 || f.left("session locked") != 2 || f.left("chunk locked") != 1 {
		t.Error("deleted a locked row")
	}
	if err = tx.Rollback(ctx); err != nil {
		t.Fatal(err)
	}
	if total, _ = f.walk(retentionPolicy()); total.Deleted != 3 {
		t.Fatal("the next walk must take them", total)
	}
}

// What commits between finding a row and deleting it counts.
func TestPruneRechecksUnderTheLock(t *testing.T) {
	f := newRetentionFixture(t)
	for _, uid := range []string{"free", "hold", "reopened", "purge"} {
		f.settled(uid, 1, 100*retentionDay)
	}
	err := pgx.BeginFunc(t.Context(), f.conn, func(tx pgx.Tx) error {
		args := f.s.retentionArgs(time.Now(), 21*retentionDay)
		rows, err := tx.Query(t.Context(), prunableSQL, append(args, tid(0), tid(1000), 10)...)
		if err != nil {
			return err
		}
		found, err := pgx.CollectRows(rows, pgx.RowToStructByPos[prunable])
		if err != nil || len(found) != 4 {
			t.Fatal(found, err)
		}
		f.exec("INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ('hold','card',true)")
		f.exec("UPDATE sessions SET last_chunk_at=now() WHERE uid='reopened'")
		f.exec("UPDATE session_chunks SET staging_purge_at=now() WHERE uid='purge'")
		n, err := prune(t.Context(), tx, args, found)
		if n != 1 {
			t.Errorf("deleted %d", n)
		}
		return err
	})
	if err != nil || f.left("free") != 0 || f.left("hold")+f.left("reopened")+f.left("purge") != 3 {
		t.Fatal(err)
	}
}

// The upload stays complete for whoever asks, and a phone that sends it again is refused, not transcribed twice.
func TestPrunedChunksKeepTheirReceipt(t *testing.T) {
	f := newRetentionFixture(t)
	ctx := t.Context()
	f.settled("owner", 3, 100*retentionDay)
	f.exec(`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed) VALUES
 ('owner',repeat('a',64),1,'upload',ARRAY['piece1','piece2','piece3'],true),
 ('owner',repeat('b',64),1,'another',ARRAY['piece1'],true)`)
	receipts := func() (whole, other BackfillReceipt) {
		t.Helper()
		if err := f.q.Tenant(ctx, "owner", func(sc *queue.Scope) (err error) {
			if whole, err = f.s.Backfill(ctx, sc.Admitting(), strings.Repeat("a", 64)); err != nil {
				return err
			}
			other, err = f.s.Backfill(ctx, sc.Admitting(), strings.Repeat("b", 64))
			return err
		}); err != nil {
			t.Fatal(err)
		}
		return whole, other
	}
	whole, other := receipts()
	if !whole.Projected || !whole.Terminal || other.Projected {
		t.Fatal(whole, other)
	}
	policy := retentionPolicy()
	policy.Rows = 2
	if total, _ := f.walk(policy); total.Deleted != 3 {
		t.Fatal(total)
	}
	if afterWhole, afterOther := receipts(); afterWhole != whole || afterOther != other {
		t.Fatalf("receipts changed: %+v %+v", afterWhole, afterOther)
	}
	err := pgx.BeginFunc(ctx, f.conn, func(tx pgx.Tx) error {
		_, err := withRepeats(ctx, tx, "owner", []session.Chunk{{UID: "owner", Key: "piece1"}}, nil)
		return err
	})
	if !errors.Is(err, session.ErrDeleted) {
		t.Fatal("a repeated upload must be refused", err)
	}
}

// A batch that runs out of time changes nothing, and the walk goes on behind it.
func TestPruneChunksTimesOutCleanly(t *testing.T) {
	f := newRetentionFixture(t)
	f.settled("owner", 2, 100*retentionDay)
	blocked := f.hold()
	if _, err := blocked.Exec(t.Context(), "LOCK TABLE session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}
	at := RetentionCursor{place: tid(0), blocks: 1}
	policy := retentionPolicy()
	policy.StatementTimeout = 50 * time.Millisecond
	batch, err := f.s.PruneChunks(t.Context(), f.conn.Conn(), time.Now(), &at, policy)
	if err == nil || batch != (RetentionBatch{Done: true}) {
		t.Fatal(batch, err)
	}
	if err = blocked.Rollback(context.WithoutCancel(t.Context())); err != nil {
		t.Fatal(err)
	}
	if total, _ := f.walk(retentionPolicy()); total.Deleted != 2 {
		t.Fatal(total)
	}
}

func TestPruneChunksNeedsEveryTable(t *testing.T) {
	f := newRetentionFixture(t)
	f.settled("owner", 1, 100*retentionDay)
	f.exec("DROP TABLE recordings")
	if _, err := f.s.PruneChunks(t.Context(), f.conn.Conn(), time.Now(), &RetentionCursor{}, retentionPolicy()); !errors.Is(err, ErrRetentionSchema) || f.left("owner") != 1 {
		t.Fatal(err)
	}
}

// A batch reads its own part of the table and looks up each session by key.
func TestPruneChunksPlan(t *testing.T) {
	f := newRetentionFixture(t)
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ('owner')`)
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_chunk_at,summary_at)
 SELECT 'owner',n::text,n::text,0,1,1,1,now()-interval '90 days',now() FROM generate_series(1,20000) n`)
	f.exec(`INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,settled_at,audio_state)
 SELECT 'owner',n::text,n::text,'complete',0,1,now()-interval '90 days',now()-interval '90 days','saved' FROM generate_series(1,20000) n`)
	f.exec("ANALYZE sessions")
	f.exec("ANALYZE session_chunks")
	args := f.s.retentionArgs(time.Now(), 21*retentionDay)
	rows, err := f.conn.Query(t.Context(), "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) "+prunableSQL, append(args, tid(10), tid(40), 500)...)
	if err != nil {
		t.Fatal(err)
	}
	lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
	plan := strings.Join(lines, "\n")
	if err != nil || !strings.Contains(plan, "Tid Range Scan on session_chunks") || !strings.Contains(plan, "sessions_pkey") ||
		strings.Contains(plan, "Seq Scan on session_chunks") || strings.Contains(plan, "Seq Scan on sessions") {
		t.Fatalf("unbounded batch: %v\n%s", err, plan)
	}
}
