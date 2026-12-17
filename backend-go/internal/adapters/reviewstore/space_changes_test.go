package reviewstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"math/big"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/reviewstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

type feedTrace struct {
	mu      sync.Mutex
	buckets []string
}

func (f *feedTrace) TraceQueryStart(ctx context.Context, _ *pgx.Conn, query pgx.TraceQueryStartData) context.Context {
	f.mu.Lock()
	defer f.mu.Unlock()
	if word, _, _ := strings.Cut(strings.ToLower(strings.TrimSpace(query.SQL)), " "); word != "" {
		f.buckets = append(f.buckets, word)
	}
	return ctx
}

func (*feedTrace) TraceQueryEnd(context.Context, *pgx.Conn, pgx.TraceQueryEndData) {}

func (f *feedTrace) reset() {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.buckets = nil
}

func (f *feedTrace) want(t *testing.T, buckets ...string) {
	t.Helper()
	f.mu.Lock()
	defer f.mu.Unlock()
	if !slices.Equal(f.buckets, buckets) {
		t.Fatalf("SQL statements = %v, want %v", f.buckets, buckets)
	}
}

func openFeedPool(t *testing.T, trace *feedTrace, migrations ...string) *pgxpool.Pool {
	t.Helper()
	cfg, err := pgxpool.ParseConfig(pgtest.New(t))
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig.Tracer = trace
	pool, err := pgxpool.NewWithConfig(t.Context(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	for _, migration := range migrations {
		body, err := os.ReadFile("../../../../backend/database/" + migration)
		if err != nil {
			t.Fatal(err)
		}
		feedExec(t, pool, string(body))
	}
	trace.reset()
	return pool
}

func feedExec(t *testing.T, pool *pgxpool.Pool, sql string, args ...any) {
	t.Helper()
	if _, err := pool.Exec(t.Context(), sql, args...); err != nil {
		t.Fatal(err)
	}
}

func TestSpaceDirectoryTwoReadsAndOwnerOnly(t *testing.T) {
	t.Parallel()
	trace := &feedTrace{}
	directory := openFeedPool(t, trace, "directory/migrations/0001_directory.sql")
	store := reviewstore.NewSpaces(directory, nil, clock.Fixed{})
	const owner = "uid-test-space"
	call := apitest.CallForTest(t, owner)
	cell, active, err := store.SpaceRoute(t.Context(), call)
	if err != nil || active || cell != "" {
		t.Fatalf("absent space = %q %v %v", cell, active, err)
	}
	trace.want(t, "select")
	feedExec(t, directory, "INSERT INTO spaces(space_id,created_at,updated_at) VALUES ($1,0,0)", owner)
	feedExec(t, directory, "INSERT INTO memberships(space_id,uid,role,created_at) VALUES ($1,$1,'member',0)", owner)
	for _, want := range []bool{false, true} {
		trace.reset()
		cell, active, err = store.SpaceRoute(t.Context(), call)
		if err != nil || cell != "cell1" || active != want {
			t.Fatalf("space = %q %v %v, want cell1 and active=%v", cell, active, err, want)
		}
		trace.want(t, "select", "select")
		feedExec(t, directory, "UPDATE memberships SET role='owner' WHERE space_id=$1", owner)
	}
	feedExec(t, directory, "UPDATE memberships SET state='revoked', revoked_at=1 WHERE space_id=$1", owner)
	if _, active, err := store.SpaceRoute(t.Context(), call); err != nil || active {
		t.Fatalf("revoked owner = %v, %v", active, err)
	}
}

type cellFeedBench struct {
	pool  *pgxpool.Pool
	store *reviewstore.SpaceStore
	trace *feedTrace
}

const feedOwner = "uid-test-space"

func openCellFeed(t *testing.T) cellFeedBench {
	t.Helper()
	trace := &feedTrace{}
	pool := openFeedPool(t, trace, "cells/migrations/0001_cells.sql", "cells/migrations/0002_write_fence.sql")
	now := time.Unix(1_800_000_000, 0).UTC()
	return cellFeedBench{pool: pool, store: reviewstore.NewSpaces(nil, pool, clock.Fixed{T: now}), trace: trace}
}

func (b cellFeedBench) pull(t *testing.T, cursor int64, limit int) (review.SpaceChangesPage, error) {
	t.Helper()
	b.trace.reset()
	return b.store.SpaceChanges(t.Context(), apitest.CallForTest(t, feedOwner), big.NewInt(cursor), limit)
}

func TestSpaceChangesUsesPhysicalPageAndBoundedSnapshot(t *testing.T) {
	t.Parallel()
	b := openCellFeed(t)
	feedExec(t, b.pool, "INSERT INTO space_heads (space_id,next_seq,epoch,updated_at) VALUES ($1,6,3,0)", feedOwner)
	feedExec(t, b.pool, `INSERT INTO change_log (space_id,seq,entity,entity_id,op,rev,actor_uid,feed,ts)
		SELECT $1,seq,'memo',id,op,seq,$1,feed,1800000000 FROM (VALUES
		(1,'z','upsert',true),(2,'a','delete',true),(3,'z','upsert',true),
		(4,'b','upsert',false),(5,'c','upsert',true),(6,'d','upsert',false)) AS v(seq,id,op,feed)`, feedOwner)
	feedExec(t, b.pool, `INSERT INTO cell_docs (space_id,entity,entity_id,author_id,rev,doc,updated_at)
		VALUES ($1,'memo','z',$1,3,'{"n":9223372036854775807, "nested":[{"$bytes":"/w=="}]}',0),
		($1,'memo','c',$1,5,'{}',0),('uid-test-other','memo','a',$1,5,'{}',0)`, feedOwner)
	first, err := b.pull(t, 0, 3)
	if err != nil || first.Head != 6 || first.Epoch != 3 || first.NextCursor != 3 ||
		len(first.Entries) != 2 || first.Entries[0].Seq != 2 || first.Entries[1].Seq != 3 ||
		len(first.Rows) != 1 || first.Rows[0].EntityID != "z" {
		t.Fatalf("coalesced first page = %+v, %v", first, err)
	}
	b.trace.want(t, "begin", "set", "select", "select", "select", "select", "select", "commit")
	var body struct {
		Number json.Number `json:"n"`
		Nested []struct {
			Bytes string `json:"$bytes"`
		} `json:"nested"`
	}
	if parseErr := json.Unmarshal(first.Rows[0].Doc, &body); parseErr != nil || body.Number.String() != "9223372036854775807" ||
		len(body.Nested) != 1 || body.Nested[0].Bytes != "/w==" {
		t.Fatalf("cell document = %+v, %v", body, parseErr)
	}
	second, err := b.pull(t, first.NextCursor, 3)
	if err != nil || second.NextCursor != 6 || len(second.Entries) != 1 || second.Entries[0].Seq != 5 || len(second.Rows) != 1 {
		t.Fatalf("second page = %+v, %v", second, err)
	}
	empty, err := b.pull(t, second.NextCursor, 3)
	if err != nil || empty.NextCursor != 6 || empty.Entries == nil || len(empty.Entries) != 0 || empty.Rows == nil || len(empty.Rows) != 0 {
		t.Fatalf("empty page = %+v, %v", empty, err)
	}
	b.trace.want(t, "begin", "set", "select", "select", "select", "select", "commit")
}

func TestSpaceChangesFloorAndTombstoneRefuseBeforeFeedRead(t *testing.T) {
	t.Parallel()
	b := openCellFeed(t)
	if _, err := b.pull(t, 0, 5); err == nil {
		t.Fatal("missing head admitted")
	}
	b.trace.want(t, "begin", "set", "select", "rollback")
	feedExec(t, b.pool, "INSERT INTO space_heads (space_id,next_seq,epoch,updated_at) VALUES ($1,9,4,0)", feedOwner)
	for _, tc := range []struct {
		cursor int64
		want   review.CursorResyncError
	}{
		{0, review.CursorResyncError{Bound: 9, Epoch: 4}},
		{10, review.CursorResyncError{Ahead: true, Bound: 9, Epoch: 4}},
	} {
		_, err := b.pull(t, tc.cursor, 5)
		refusal, ok := errors.AsType[*review.CursorResyncError](err)
		if !ok || *refusal != tc.want {
			t.Fatalf("cursor %d = %v (%+v), want %+v", tc.cursor, err, refusal, tc.want)
		}
		b.trace.want(t, "begin", "set", "select", "select", "rollback")
	}
	feedExec(t, b.pool, "INSERT INTO sync_cursors (space_id,device_id,last_seq,last_seen_at) VALUES ($1,'active',3,1800000000),($1,'old',0,0)", feedOwner)
	if _, err := b.pull(t, 3, 5); err != nil {
		t.Fatalf("active device lowers retention floor: %v", err)
	}
	feedExec(t, b.pool, "UPDATE space_heads SET tombstoned=true WHERE space_id=$1", feedOwner)
	if _, err := b.pull(t, 3, 5); err == nil {
		t.Fatal("tombstoned space admitted")
	}
	b.trace.want(t, "begin", "set", "select", "rollback")
}
