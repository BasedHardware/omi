package sessionstore

import (
	_ "embed"
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

//go:embed audio_owed_index.sql
var audioOwedIndexSQL string

// TestAudioOwedIndexHasTheOrderOfClaims fails when the tries or the order change in only one of the two places.
func TestAudioOwedIndexHasTheOrderOfClaims(t *testing.T) {
	_, keys, _ := strings.Cut(audioOwedIndexSQL, "ON sessions (")
	if !strings.HasPrefix(strings.TrimSpace(keys), "("+audioClaimOrder+"),") {
		t.Fatal("the first key of audio_owed_index.sql is not audioClaimOrder, so no claim uses the index")
	}
}

// TestAudioOwedIndex claims from the same rows with and without the operator's index. Of 60,000 sessions, 900 have owed
// a save for days and 100 for an hour. A quarter each is unmarked, marked, marked with all tries used, and marked but
// out for a save. One is deleted.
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
	// Few rows on a page make the table as large as one with ten times the sessions. A small one is cheaper to read whole.
	exec("ALTER TABLE sessions SET (fillfactor=10)")
	exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,revision,flushed)
		SELECT 'owner',n,n,n,n+1,$1::timestamptz-CASE WHEN n<=100 THEN interval '1 hour' ELSE interval '3 days' END,1,1
		FROM generate_series(1,60000) n`, now)
	// The marks are in another order than the retry times, half a second beside them so that no two places are equal.
	owe := func() {
		t.Helper()
		exec(`UPDATE sessions s SET
				audio_retry_at=CASE WHEN n%4=3 THEN $1::timestamptz+interval '10 minutes' ELSE last_chunk_at+n*interval '1 second' END,
				audio_mark_at=CASE WHEN n%4>0 THEN last_chunk_at+(n*7%1000+0.5)*interval '1 second' END,
				audio_mark_tries=CASE n%4 WHEN 1 THEN 7 WHEN 2 THEN 8 WHEN 3 THEN 7 END
			FROM generate_series(1,1000) n WHERE s.uid='owner' AND s.session_id=n::text`, now)
	}
	owe()
	exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='1000'", now)
	exec("VACUUM ANALYZE sessions")

	// Each session is read to choose, to lock and to change it. With the index no other one that owes a save may be read.
	indexed := false
	counter := func(name string) int64 {
		t.Helper()
		exec("SELECT pg_stat_force_next_flush()")
		return read("SELECT " + name + " FROM pg_stat_user_tables WHERE relname='sessions'")
	}
	claimed := func(name string, take int, claim func() ([]AudioTarget, error)) []string {
		t.Helper()
		scans, fetched := counter("seq_scan"), counter("idx_tup_fetch")
		targets, claimErr := claim()
		if claimErr != nil || len(targets) != take {
			t.Fatal(name, len(targets), claimErr)
		}
		if n := counter("seq_scan") - scans; indexed && n != 0 {
			t.Errorf("%s read the whole table with the index", name)
		}
		if n := counter("idx_tup_fetch") - fetched; indexed && n > int64(4*take+8) {
			t.Errorf("%s read %d sessions to take %d", name, n, take)
		}
		ids := make([]string, 0, take)
		for _, target := range targets {
			ids = append(ids, target.ID)
		}
		slices.Sort(ids) // A claim answers in no order. The claims of one session each below show it.
		return ids
	}
	type outcome struct {
		LastDay, Longest []string // In the order of claims.
		Batch, Sweep     []string
		Owed             int64
	}
	run := func() (got outcome) {
		t.Helper()
		half := func(name string, since time.Time, take int) (order []string) {
			t.Helper()
			owe()
			claimed(name, take, func() ([]AudioTarget, error) { return s.claimAudio(ctx, now, since, take) })
			owe()
			for range 40 {
				order = append(order, claimed(name, 1, func() ([]AudioTarget, error) { return s.claimAudio(ctx, now, since, 1) })...)
			}
			return order
		}
		got.LastDay = half("a claim for the last day", now.Add(-24*time.Hour), 48)
		got.Longest = half("a claim of the longest owed", time.Time{}, 16)
		owe()
		got.Batch = claimed("a claim of both", 64, func() ([]AudioTarget, error) { return s.ClaimAudio(ctx, now, 64) })
		owe()
		got.Sweep = claimed("the sweep", 500, func() ([]AudioTarget, error) { return s.OverdueAudio(ctx, now) })
		scans := counter("seq_scan")
		if got.Owed, _, err = s.OwedAudio(ctx); err != nil {
			t.Fatal(err)
		}
		if n := counter("seq_scan") - scans; indexed && n != 0 {
			t.Error("the count read the whole table with the index")
		}
		return got
	}

	without := run()
	// By hand: 2 and 6 used all their tries and 4 has no mark, so they go by their retry time. 1 is marked for 7.5 seconds.
	if first := []string{"2", "4", "6", "1", "8", "10"}; !slices.Equal(without.LastDay[:6], first) || without.Owed != 999 {
		t.Fatalf("claimed %v first and counted %d without the index", without.LastDay[:6], without.Owed)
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
	indexed = true
	// Postgres plans a prepared statement either for its parameters or once for all. Which one is its own choice.
	for _, mode := range []string{"force_custom_plan", "force_generic_plan"} {
		exec("SET plan_cache_mode=" + mode)
		if with := run(); fmt.Sprint(with) != fmt.Sprint(without) {
			t.Errorf("%s: the index changed what is claimed or counted:\n%v\n%v", mode, with, without)
		}
	}
}
