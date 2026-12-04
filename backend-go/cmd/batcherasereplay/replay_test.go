package main

import (
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchstore"
	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestRestoreReplaysPreEraseSnapshotToZeroRows(t *testing.T) {
	t.Parallel()
	source := pgtest.New(t)
	target := pgtest.New(t)
	n := seedRestoreSource(t, source)
	snapshot(t, source, target)

	pool, store := openDB(t, target)
	var deletes, lists atomic.Int32
	objects := restoreObjects(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodDelete {
			deletes.Add(1)
			if r.URL.Query().Get("generation") != "21" || r.URL.Query().Get("ifGenerationMatch") != "21" {
				t.Error("restore did not delete the snapshot's exact object generation")
			}
			w.WriteHeader(http.StatusNotFound)
			return
		}
		lists.Add(1)
		w.Header().Set("Content-Type", "application/json")
		if _, err := io.WriteString(w, "{}"); err != nil {
			t.Error(err)
		}
	})
	ctx := t.Context()
	e := batch.Eraser{Queue: store, Backend: batchobjects.OfflineRestore{Pool: pool, Storage: objects}, Objects: objects}
	if _, err := store.Get(ctx, n.Key); err != nil {
		t.Fatal("pre-erase snapshot did not restore the queue job")
	}

	journalAt := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	data := export{Version: 1, RestoredAt: journalAt, CoveredFrom: journalAt.Add(-time.Hour), CoveredTo: journalAt.Add(time.Hour),
		Entries: []intent{{AuthorizedAt: journalAt.Add(time.Minute), Tenant: n.Tenant, Epoch: 1,
			Kind: batch.EraseProtection, Generation: pointer(int64(2))}}}
	if err := replay(ctx, data, e); err != nil {
		t.Fatal(err)
	}
	assertRows(t, pool, "batch_units", 0)
	assertRows(t, pool, "batch_artifacts", 0)
	assertRows(t, pool, "queue_jobs", 0)
	assertRows(t, pool, "queue_erasure", 0)
	assertRows(t, pool, "batch_owners", 1)
	if _, err := store.Enqueue(ctx, n); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("old job was admitted: %v", err)
	}
	next := n
	next.Key += "-new"
	if _, err := store.Enqueue(ctx, next); err != nil {
		t.Fatalf("protection left a tenant tombstone: %v", err)
	}
	if deletes.Load() != 1 || lists.Load() != 1 {
		t.Fatalf("snapshot cleanup did not reach both object paths: deletes=%d lists=%d", deletes.Load(), lists.Load())
	}
	data.Entries = append(data.Entries, intent{AuthorizedAt: journalAt.Add(2 * time.Minute), Tenant: n.Tenant,
		Kind: batch.EraseAccount, Generation: pointer(int64(0))})
	for range 2 {
		if err := replay(ctx, data, e); err != nil {
			t.Fatal(err)
		}
	}
	for _, table := range []string{"queue_tenants", "queue_jobs", "batch_owners", "batch_uploads",
		"batch_units", "batch_artifacts", "batch_paid_operations", "batch_erased_log", "batch_erase_fences"} {
		assertRows(t, pool, table, 0)
	}
	assertRows(t, pool, "queue_erasure", 1)
}

func seedRestoreSource(t *testing.T, dsn string) queue.NewJob {
	t.Helper()
	pool, store := openDB(t, dsn)
	ctx := t.Context()
	if err := store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := batchstore.New(pool, nil).Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	n, err := batch.NewJob(batch.Job{
		Kind: batch.KindComputeFresh, OwnerID: "fixture", Epoch: 1, SegmentID: "segment", FundingExempt: true,
	})
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.Enqueue(ctx, n); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `
INSERT INTO batch_owners (uid,engine_epoch,log_sequence,log_tail,projected_sequence,seed)
VALUES ('fixture',1,0,'',0,'{}');
INSERT INTO batch_uploads (uid,engine_epoch,upload_id,envelope_digest,privacy_generation,unit_count,state)
VALUES ('fixture',1,'upload','digest',1,1,'admitted');
INSERT INTO batch_units (uid,engine_epoch,unit_id,upload_id,ordinal,capture_at_s,privacy_generation,
                         conversation_ids,envelope,initial_state,reason,state)
VALUES ('fixture',1,'segment','upload',0,1,1,ARRAY['conversation'],'{}','pending','','pending');
INSERT INTO batch_artifacts (uid,engine_epoch,unit_id,object_ref,generation,privacy_generation,kind)
VALUES ('fixture',1,'segment','gs://sync-fixture/syncing/fixture/object',21,1,'input');
INSERT INTO batch_paid_operations (uid,engine_epoch,unit_id,operation,vendor,state,reserved_at)
VALUES ('fixture',1,'segment','operation','fixture','reserved',now())`); err != nil {
		t.Fatal(err)
	}
	store.Close()
	pool.Close()
	return n
}

func openDB(t *testing.T, dsn string) (*pgxpool.Pool, *queue.Store) {
	t.Helper()
	pool, err := pgxpool.New(t.Context(), dsn)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	store, err := queue.Open(t.Context(), dsn, offlineQueueConfig(), batch.Declarations(), nil, clock.System{})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(store.Close)
	return pool, store
}

func snapshot(t *testing.T, source, target string) {
	t.Helper()
	to, err := url.Parse(target)
	if err != nil {
		t.Fatal(err)
	}
	from, err := url.Parse(source)
	if err != nil {
		t.Fatal(err)
	}
	targetID := pgx.Identifier{strings.TrimPrefix(to.Path, "/")}.Sanitize()
	sourceID := pgx.Identifier{strings.TrimPrefix(from.Path, "/")}.Sanitize()
	conn, err := pgx.Connect(t.Context(), os.Getenv(pgtest.URLEnv))
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := conn.Close(t.Context()); err != nil {
			t.Error(err)
		}
	}()
	if _, err := conn.Exec(t.Context(), "DROP DATABASE "+targetID); err != nil {
		t.Fatal(err)
	}
	if _, err := conn.Exec(t.Context(), "CREATE DATABASE "+targetID+" TEMPLATE "+sourceID); err != nil {
		t.Fatal(err)
	}
}

func assertRows(t *testing.T, pool *pgxpool.Pool, table string, expected int) {
	t.Helper()
	var n int
	err := pool.QueryRow(t.Context(), "SELECT count(*) FROM "+pgx.Identifier{table}.Sanitize()).Scan(&n)
	if err != nil || n != expected {
		t.Fatalf("%s: rows=%d, want=%d, err=%v", table, n, expected, err)
	}
}

func restoreObjects(t *testing.T, handler http.HandlerFunc) batchobjects.Store {
	t.Helper()
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	s, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return batchobjects.Store{Objects: s.Objects, Bucket: "batch-fixture", SyncBucket: "sync-fixture", Namespace: "batch_pipeline_dev"}
}

func pointer[T any](x T) *T { return &x }

func TestReplayValidatesWholeJournalBeforeErasing(t *testing.T) {
	t.Parallel()
	now := time.Now().UTC()
	data := export{Version: 1, RestoredAt: now, CoveredFrom: now, CoveredTo: now, Entries: []intent{
		{AuthorizedAt: now, Tenant: "fixture", Kind: batch.EraseAccount, Generation: pointer(int64(0))},
		{AuthorizedAt: now, Tenant: "other", Kind: batch.EraseAccount},
	}}
	if err := replay(t.Context(), data, batch.Eraser{}); !errors.Is(err, errJournal) {
		t.Fatalf("unexpected malformed journal result: %v", err)
	}
	if _, err := decodeJournal(strings.NewReader(`{}{}`)); !errors.Is(err, errJournal) {
		t.Fatalf("accepted multiple exports: %v", err)
	}
}
