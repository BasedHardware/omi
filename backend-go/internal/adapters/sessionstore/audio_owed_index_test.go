package sessionstore

import (
	_ "embed"
	"maps"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

//go:embed audio_owed_index.sql
var audioOwedIndexSQL string

// TestAudioOwedIndex claims from the same rows with and without the operator's index. Of 60,000 sessions, 900 have
// owed a save for days, 100 for an hour, and one of them is deleted.
func TestAudioOwedIndex(t *testing.T) {
	migrated, _ := testStore(t)
	ctx := t.Context()
	cfg := migrated.pool.Config()
	cfg.MaxConns = 1 // One connection, so its own flush makes every counter below complete.
	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	s := New(pool, nil)
	exec := func(sql string, args ...any) {
		t.Helper()
		if _, execErr := pool.Exec(ctx, sql, args...); execErr != nil {
			t.Fatal(execErr)
		}
	}
	read := func(sql string) (n int64) {
		t.Helper()
		if readErr := pool.QueryRow(ctx, sql).Scan(&n); readErr != nil {
			t.Fatal(readErr)
		}
		return n
	}
	now := time.Now()
	exec("INSERT INTO queue_tenants(uid) VALUES ('owner')")
	exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,revision,flushed)
		SELECT 'owner',n,n,n,n+1,$1::timestamptz-CASE WHEN n<=100 THEN interval '1 hour' ELSE interval '3 days' END,1,1
		FROM generate_series(1,60000) n`, now)
	owe := func() {
		t.Helper()
		exec(`UPDATE sessions SET audio_retry_at=CASE WHEN session_id::int<=1000 THEN last_chunk_at+session_id::int*interval '1 second' END`)
	}
	owe()
	exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='1000'", now)
	exec("VACUUM ANALYZE sessions")

	claim := func() (claimed map[string]bool, counted int64) {
		t.Helper()
		targets, claimErr := s.ClaimAudio(ctx, now, 64)
		if claimErr != nil {
			t.Fatal(claimErr)
		}
		claimed = map[string]bool{}
		for _, target := range targets {
			claimed[target.ID] = true
		}
		counted, _, claimErr = s.OwedAudio(ctx)
		if claimErr != nil {
			t.Fatal(claimErr)
		}
		return claimed, counted
	}
	without, countedWithout := claim()
	if len(without) != 64 || countedWithout != 999 {
		t.Fatalf("claimed %d and counted %d without the index", len(without), countedWithout)
	}

	if read("SELECT count(*) FROM pg_class WHERE relname='session_audio_owed'") != 0 {
		t.Fatal("a migration created the index: only an operator may")
	}
	owe()
	if err = pgx.BeginFunc(ctx, pool, func(tx pgx.Tx) error { _, txErr := tx.Exec(ctx, audioOwedIndexSQL); return txErr }); err == nil {
		t.Fatal("the statement runs in a transaction, so it is not CONCURRENTLY and blocks every write")
	}
	exec(audioOwedIndexSQL)
	if n := read("SELECT reltuples::bigint FROM pg_class WHERE relname='session_audio_owed'"); n != 999 {
		t.Fatalf("the index holds %d sessions, not only those that owe a save", n)
	}
	const scans = "SELECT seq_scan FROM pg_stat_user_tables WHERE relname='sessions'"
	const fetched = "SELECT idx_tup_fetch FROM pg_stat_user_tables WHERE relname='sessions'"
	flush := func() { t.Helper(); exec("SELECT pg_stat_force_next_flush()") }
	// Each session is read to choose, to lock and to change it. The others that owe a save must not be read.
	for _, part := range []struct {
		name  string
		since time.Time
		limit int
	}{{"for the last day", now.Add(-24 * time.Hour), 48}, {"of the longest owed", time.Time{}, 16}} {
		flush()
		fetchedBefore := read(fetched)
		targets, claimErr := s.claimAudio(ctx, now, part.since, part.limit)
		if claimErr != nil || len(targets) != part.limit {
			t.Fatal(part.name, len(targets), claimErr)
		}
		flush()
		if n := read(fetched) - fetchedBefore; n > int64(4*part.limit+8) {
			t.Errorf("a claim %s read %d sessions", part.name, n)
		}
	}
	owe()
	flush()
	scansBefore := read(scans) // After owe, which reads the whole table itself.
	with, countedWith := claim()
	if _, err = s.OverdueAudio(ctx, now); err != nil {
		t.Fatal(err)
	}
	flush()
	if n := read(scans) - scansBefore; n != 0 {
		t.Errorf("%d reads of the whole table with the index", n)
	}
	if !maps.Equal(with, without) || countedWith != countedWithout {
		t.Errorf("the index changed what is claimed or counted: %d, %d", len(with), countedWith)
	}
}
