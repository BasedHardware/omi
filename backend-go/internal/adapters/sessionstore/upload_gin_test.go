package sessionstore

import (
	"errors"
	"os"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func TestUploadGINLimit(t *testing.T) {
	read := func(path string) string {
		t.Helper()
		b, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	resetGIN := read("rollback/024_reset_upload_gin_limit.sql")
	publication := read("../sessionprivacy/migrations/007_publication_parked.sql")
	for _, tc := range []struct {
		name string
		busy int
	}{
		{"immediate", 0}, {"second", 1}, {"busy", 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s, _ := testStore(t)
			ctx := t.Context()
			must := func(sql string, args ...any) {
				t.Helper()
				if _, err := s.pool.Exec(ctx, sql, args...); err != nil {
					t.Fatal(err)
				}
			}
			check := func(want bool) {
				t.Helper()
				var set, receipt bool
				err := s.pool.QueryRow(ctx, `SELECT COALESCE(reloptions, '{}') @> ARRAY['gin_pending_list_limit=256'],
   EXISTS(SELECT FROM schema_sessionstore WHERE name=$1)
   FROM pg_class WHERE oid='public.session_upload_lookup'::regclass`, tuneUploadGIN).Scan(&set, &receipt)
				if err != nil || set != want || !receipt {
					t.Fatalf("set=%t want=%t receipt=%t err=%v", set, want, receipt, err)
				}
			}
			must(publication)
			check(true)
			must(resetGIN)
			check(false)
			must("DELETE FROM schema_sessionstore WHERE name=$1", tuneUploadGIN)
			var blocker pgx.Tx
			if tc.busy > 0 {
				var err error
				blocker, err = s.pool.Begin(ctx)
				if err != nil {
					t.Fatal(err)
				}
				defer func() {
					if rollbackErr := blocker.Rollback(ctx); rollbackErr != nil && !errors.Is(rollbackErr, pgx.ErrTxClosed) {
						t.Error(rollbackErr)
					}
				}()
				if _, err = blocker.Exec(ctx, "SELECT FROM public.session_chunks WHERE upload_ids @> ARRAY['probe']::text[] LIMIT 1"); err != nil {
					t.Fatal(err)
				}
				var held bool
				if err = blocker.QueryRow(ctx, "SELECT EXISTS(SELECT FROM pg_locks WHERE pid=pg_backend_pid() AND relation='public.session_upload_lookup'::regclass AND granted)").Scan(&held); err != nil || !held {
					t.Fatalf("index lock=%t err=%v", held, err)
				}
			}
			start := time.Now()
			done := make(chan error, 1)
			go func() { done <- s.Migrate(ctx) }()
			if tc.busy == 1 {
				select {
				case err := <-done:
					t.Fatalf("completed before lock release: %v", err)
				case <-time.After(2500 * time.Millisecond):
					if err := blocker.Rollback(ctx); err != nil {
						t.Fatal(err)
					}
				}
			}
			err := <-done
			elapsed := time.Since(start)
			if tc.busy == 3 {
				if rollbackErr := blocker.Rollback(ctx); rollbackErr != nil {
					t.Fatal(rollbackErr)
				}
			}
			if err != nil || elapsed < time.Duration(tc.busy)*2*time.Second {
				t.Fatalf("elapsed=%s err=%v", elapsed, err)
			}
			check(tc.busy < 3)
			if err = s.Ready(ctx); err != nil {
				t.Fatal(err)
			}
			if err = s.Migrate(ctx); err != nil {
				t.Fatal(err)
			}
			check(tc.busy < 3)
			if tc.busy < 3 {
				must(resetGIN)
			}
			check(false)
		})
	}
}

func TestUploadGINRejectsUnexpectedLimit(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, "ALTER INDEX public.session_upload_lookup SET (gin_pending_list_limit=1024)"); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, "DELETE FROM schema_sessionstore WHERE name=$1", tuneUploadGIN); err != nil {
		t.Fatal(err)
	}
	if err := s.Migrate(ctx); err == nil {
		t.Fatal("unexpected local limit accepted")
	}
	var unchanged bool
	err := s.pool.QueryRow(ctx, `SELECT reloptions @> ARRAY['gin_pending_list_limit=1024']
  AND NOT EXISTS(SELECT FROM schema_sessionstore WHERE name=$1)
  FROM pg_class WHERE oid='public.session_upload_lookup'::regclass`, tuneUploadGIN).Scan(&unchanged)
	if err != nil || !unchanged {
		t.Fatalf("unchanged=%t err=%v", unchanged, err)
	}
}
