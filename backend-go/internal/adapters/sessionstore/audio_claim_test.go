package sessionstore

import (
	"context"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

// Settled sessions with a retryable piece and deleted sessions both stay in
// session_audio_age. The first due session has thousands of pieces of its own.
func TestAudioClaimPlan(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	_, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,last_result_at,audio_retry_at,deleted_at)
		SELECT 'owner', n::text, 0, 1, 1, 1, '2026-12-27',
			CASE WHEN n<0 THEN NULL WHEN n IN (0,1) THEN '2026-12-28 00:01Z'::timestamptz
				ELSE '2026-12-28 00:00Z'::timestamptz - n * interval '1 minute' END,
			CASE WHEN n<0 AND n%2=0 THEN '2026-12-27'::timestamptz END
		FROM generate_series(-40000,18) n;
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,received_at,object_uri,object_generation,result,audio_state)
		SELECT 'owner', n::text, n||'-'||k, 0, 1, 'complete',
			'2026-12-15 00:00Z'::timestamptz + n * interval '1 minute', 'gs://bucket/piece', 7, '{}',
			CASE WHEN n<0 THEN 'conflict' WHEN n IN (1,18) THEN 'saved' END
		FROM generate_series(-40000,18) n CROSS JOIN LATERAL generate_series(1,CASE WHEN n=2 THEN 4000 ELSE 1 END) k;
		ANALYZE sessions;
		ANALYZE session_chunks;`)
	if err != nil {
		t.Fatal(err)
	}
	checkAudioPlan(t, s, "force_custom_plan")
	checkAudioPlan(t, s, "force_generic_plan")
	// Session 0 is retrying, 1 was handed back and 18 has only a listing
	// left. At lease expiry 0 and 1 become eligible again exactly once.
	for _, tc := range []struct {
		at   time.Time
		want string
	}{
		{now, "2 3 4 5 6 7 8 9"}, {now, "10 11 12 13 14 15 16 17"}, {now, "18"}, {now, ""},
		{now.Add(time.Minute), "0 1"}, {now.Add(time.Minute), ""},
	} {
		claimCtx, cancel := context.WithTimeout(ctx, time.Second)
		start := time.Now()
		claims, _, err := s.ClaimAudio(claimCtx, tc.at, 8)
		cancel()
		elapsed := time.Since(start)
		t.Logf("claim took %v", elapsed)
		if elapsed >= time.Second {
			t.Errorf("claim exceeded one second")
		}
		if err != nil {
			t.Fatal(err)
		}
		var ids []string
		for _, claim := range claims {
			ids = append(ids, claim.ID)
		}
		if got := strings.Join(ids, " "); got != tc.want {
			t.Fatalf("claimed %q, want %q", got, tc.want)
		}
	}
}

func checkAudioPlan(t *testing.T, s *Store, mode string) {
	t.Helper()
	ctx := t.Context()
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := tx.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = tx.Exec(ctx, "SET LOCAL plan_cache_mode="+mode+"; PREPARE claim AS "+audioPageSQL); err != nil {
		t.Fatal(err)
	}
	rows, err := tx.Query(ctx, `EXPLAIN (ANALYZE, BUFFERS) EXECUTE claim('2026-12-15 00:02Z',256,'2026-12-28 00:00Z','2026-12-28 01:00Z','2026-12-01 00:00Z')`)
	if err != nil {
		t.Fatal(err)
	}
	lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	plan := strings.Join(lines, "\n")
	if _, err := tx.Exec(ctx, "DEALLOCATE claim"); err != nil {
		t.Fatal(err)
	}
	t.Log(mode, plan)
	if !strings.Contains(plan, "sessions_pkey") || !strings.Contains(plan, "session_audio_age") ||
		strings.Contains(plan, "Seq Scan on session") || strings.Contains(plan, "session_chunks_order") ||
		strings.Contains(plan, "loops=4000") {
		t.Error("expected age index and one session lookup for the long recording")
	}
}

// Force the soft budget to run out between pages. A short first call
// checkpoints the empty prefix. A short second one commits a partial lease.
func TestAudioClaimResumesAtPageBoundary(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	_, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,audio_retry_at)
		SELECT 'owner', n::text,0,1,1,1,CASE WHEN n IN (257,513) THEN '2026-12-27'::timestamptz END
		FROM generate_series(1,513) n;
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,received_at,object_uri,object_generation,result)
		SELECT 'owner', n::text, n::text,0,1,'complete','2026-12-15 00:00Z'::timestamptz+n*interval '1 second',
			'gs://bucket/piece',7,'{}' FROM generate_series(1,513) n;`)
	if err != nil {
		t.Fatal(err)
	}
	budget, cancel := context.WithCancel(ctx)
	cancel()
	for i, want := range []string{"", "257", "", "513"} {
		batch, more, claimErr := s.claimAudio(ctx, budget, now, 8)
		var ids []string
		for _, target := range batch {
			ids = append(ids, target.ID)
		}
		if claimErr != nil || !more || strings.Join(ids, " ") != want {
			t.Fatalf("page %d got %+v more=%t, want %q: %v", i, batch, more, want, claimErr)
		}
	}
	// A lock at the checkpoint leaves neither a lease nor a later starting point.
	if _, err = s.pool.Exec(ctx, "UPDATE sessions SET audio_retry_at=$1 WHERE session_id='513'", now); err != nil {
		t.Fatal(err)
	}
	err = pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		if _, lockErr := tx.Exec(ctx, "SELECT FROM sessions WHERE session_id='513' FOR UPDATE"); lockErr != nil {
			return lockErr
		}
		if batch, more, claimErr := s.claimAudio(ctx, budget, now, 8); claimErr != nil || more || len(batch) != 0 {
			t.Errorf("locked page got %+v more=%t: %v", batch, more, claimErr)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if batch, more, err := s.ClaimAudio(ctx, now, 8); err != nil || more || len(batch) != 1 || batch[0].ID != "513" {
		t.Fatal(batch, more, err)
	}
}

func TestAudioClaimRetriesWhileAnotherWalkOwnsThePrefix(t *testing.T) {
	s, _ := testStore(t)
	s.audioWalk.refreshing = make(chan struct{})
	budget, cancel := context.WithCancel(t.Context())
	cancel()
	batch, more, err := s.claimAudio(t.Context(), budget, time.Now(), 8)
	if err != nil || !more || len(batch) != 0 {
		t.Fatal(batch, more, err)
	}
}

func TestAudioClaimRefreshDoesNotBlockOrLoseItsPlace(t *testing.T) {
	var walk audioWalk
	ctx, cancel := context.WithTimeout(t.Context(), time.Second)
	defer cancel()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	walk.place = audioPlace{from: now.Add(-time.Hour), expires: now.Add(time.Second)}
	floor := now.Add(-14 * 24 * time.Hour)
	fresh, leader, err := walk.start(ctx, now, floor)
	if err != nil || !leader || !fresh.from.Equal(floor) {
		t.Fatal(fresh, leader, err)
	}
	old, other, err := walk.start(ctx, now, floor)
	if err != nil || other || old != walk.place {
		t.Fatal(old, other, err)
	}
	fresh.from = now.Add(-2 * time.Hour)
	walk.finish(fresh, leader, true, nil)
	walk.finish(old, other, true, nil)
	if walk.place != fresh {
		t.Fatal("slow follower replaced the refresh")
	}
}
