package sessionstore

import (
	"context"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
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
	if _, err = s.pool.Exec(ctx, `VACUUM ANALYZE session_chunks`); err != nil {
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
	// Retrying 0 and 1 must lease directly via sessions_pkey without rewinding p.from back into the 40k settled prefix.
	s.audioWalk.mu.Lock()
	afterRetries := s.audioWalk.place.from
	s.audioWalk.mu.Unlock()
	if !afterRetries.After(time.Date(2026, 12, 15, 0, 15, 0, 0, time.UTC)) {
		t.Fatalf("expected walk cursor to stay past settled prefix after direct retry claim, got %v", afterRetries)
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
	if _, err = tx.Exec(ctx, "SET LOCAL plan_cache_mode="+mode+"; PREPARE claim AS "+audioPageCoverSQL); err != nil {
		t.Fatal(err)
	}
	rows, err := tx.Query(ctx, `EXPLAIN (ANALYZE, BUFFERS) EXECUTE claim('2026-12-15 00:02Z',256,'2026-12-28 00:00Z','2026-12-28 01:00Z')`)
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
	if !strings.Contains(plan, "sessions_pkey") ||
		!strings.Contains(plan, "Index Only Scan using session_audio_age_cover") ||
		!strings.Contains(plan, "Heap Fetches: 0") ||
		strings.Contains(plan, "Seq Scan on session") || strings.Contains(plan, "session_chunks_order") ||
		strings.Contains(plan, "loops=4000") {
		t.Error("expected Index Only Scan using session_audio_age_cover with Heap Fetches: 0 and one session lookup for the long recording")
	}
}

// Force the soft budget to run out between pages. A short first call
// checkpoints the empty prefix. A short second one commits a partial lease.
func TestAudioClaimResumesAtPageBoundary(t *testing.T) {
	t.Parallel()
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
	t.Parallel()
	s, _ := testStore(t)
	s.audioWalk.refreshing = make(chan struct{})
	budget, cancel := context.WithCancel(t.Context())
	cancel()
	batch, more, err := s.claimAudio(t.Context(), budget, time.Now(), 8)
	if err != nil || !more || len(batch) != 0 {
		t.Fatal(batch, more, err)
	}
}

func sameAudioPlace(a, b audioPlace) bool {
	return a.from.Equal(b.from) && a.expires.Equal(b.expires) &&
		a.retryFrom.Equal(b.retryFrom) && a.retryAt.Equal(b.retryAt) &&
		maps.Equal(a.retries, b.retries)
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
	if err != nil || other || !sameAudioPlace(old, walk.place) {
		t.Fatal(old, other, err)
	}
	fresh.from = now.Add(-2 * time.Hour)
	walk.finish(fresh, leader, true, nil)
	walk.finish(old, other, true, nil)
	if !sameAudioPlace(walk.place, fresh) {
		t.Fatal("slow follower replaced the refresh")
	}
}

func TestAudioClaimDirectRetryTracksReleaseAndEviction(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	_, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,last_result_at,audio_retry_at)
		VALUES
			('owner', 'retry-1', 0, 1, 1, 1, '2026-12-27', '2026-12-28 00:01Z'),
			('owner', 'retry-2', 0, 1, 1, 1, '2026-12-27', '2026-12-28 00:01Z'),
			('owner', 'due-now', 0, 1, 1, 1, '2026-12-27', '2026-12-27 23:00Z');
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,received_at,object_uri,object_generation,result)
		VALUES
			('owner', 'retry-1', 'c1', 0, 1, 'complete', '2026-12-15 00:01Z', 'gs://bucket/p1', 7, '{}'),
			('owner', 'retry-2', 'c2', 0, 1, 'complete', '2026-12-15 00:02Z', 'gs://bucket/p2', 7, '{}'),
			('owner', 'due-now', 'c3', 0, 1, 'complete', '2026-12-15 00:03Z', 'gs://bucket/p3', 7, '{}');`)
	if err != nil {
		t.Fatal(err)
	}
	// First claim leases due-now and records retry-1/retry-2 in p.retries.
	claims, _, err := s.ClaimAudio(ctx, now, 8)
	if err != nil || len(claims) != 1 || claims[0].ID != "due-now" {
		t.Fatalf("first claim = %+v, err=%v", claims, err)
	}
	// Second claim finishes advancing past due-now (now leased to now+15m).
	claims, _, err = s.ClaimAudio(ctx, now, 8)
	if err != nil || len(claims) != 0 {
		t.Fatalf("second claim = %+v, err=%v", claims, err)
	}
	// At now+1m, retry-1 and retry-2 are leased directly via sessions_pkey and stay tracked for AudioRetry.
	t1 := now.Add(time.Minute)
	claims, _, err = s.ClaimAudio(ctx, t1, 8)
	if err != nil || len(claims) != 2 || claims[0].ID != "retry-1" || claims[1].ID != "retry-2" {
		t.Fatalf("retry claim = %+v, err=%v", claims, err)
	}
	// SettleAudio on retry-1 immediately evicts it from p.retries.
	if err = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		return s.SettleAudio(ctx, sc.Admitting(), "retry-1", map[string][]string{"saved": {"c1"}}, true, t1)
	}); err != nil {
		t.Fatal(err)
	}
	s.audioWalk.mu.Lock()
	_, stillHas1 := s.audioWalk.place.retries[audioKey{uid: "owner", id: "retry-1"}]
	_, stillHas2 := s.audioWalk.place.retries[audioKey{uid: "owner", id: "retry-2"}]
	s.audioWalk.mu.Unlock()
	if stillHas1 || !stillHas2 {
		t.Fatalf("expected retry-1 evicted and retry-2 retained, got has1=%t has2=%t", stillHas1, stillHas2)
	}
	// Simulate another pod settling due-now directly in Postgres before now+15m; retry-2 stays unsettled.
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET audio_retry_at=NULL WHERE uid='owner' AND session_id='due-now'`); err != nil {
		t.Fatal(err)
	}
	// At t1+AudioRetry, retry-2 is leased again without rewinding p.from, and settled due-now is evicted.
	t2 := t1.Add(AudioRetry)
	claims, _, err = s.ClaimAudio(ctx, t2, 8)
	if err != nil || len(claims) != 1 || claims[0].ID != "retry-2" {
		t.Fatalf("second retry claim = %+v, err=%v", claims, err)
	}
	s.audioWalk.mu.Lock()
	_, stillHasDueNow := s.audioWalk.place.retries[audioKey{uid: "owner", id: "due-now"}]
	fromAfter := s.audioWalk.place.from
	s.audioWalk.mu.Unlock()
	if stillHasDueNow {
		t.Fatal("expected settled due-now to be evicted on retry check")
	}
	if !fromAfter.After(time.Date(2026, 12, 15, 0, 3, 0, 0, time.UTC)) {
		t.Fatalf("expected p.from to stay past c3 without rewinding, got %v", fromAfter)
	}
}

func TestAudioClaimSerializesConcurrentWalksPerReplica(t *testing.T) {
	var walk audioWalk
	if err := walk.acquire(t.Context()); err != nil {
		t.Fatal(err)
	}
	expired, cancel := context.WithCancel(t.Context())
	cancel()
	if err := walk.acquire(expired); err == nil {
		t.Fatal("expected second concurrent acquire to wait until budget expiry")
	}
	unblocked := make(chan error, 1)
	go func() {
		unblocked <- walk.acquire(t.Context())
	}()
	select {
	case err := <-unblocked:
		t.Fatalf("second acquire completed while first held slot: %v", err)
	case <-time.After(20 * time.Millisecond):
	}
	walk.release()
	select {
	case err := <-unblocked:
		if err != nil {
			t.Fatalf("second acquire failed after release: %v", err)
		}
		walk.release()
	case <-time.After(time.Second):
		t.Fatal("second acquire did not wake after release")
	}
}

func TestAudioClaimConcurrentSettleEvictionSurvivesFinish(t *testing.T) {
	t.Parallel()
	var walk audioWalk
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	k := audioKey{uid: "owner", id: "retry-1"}
	walk.place = audioPlace{
		from:    now.Add(-time.Hour),
		expires: now.Add(time.Hour),
		retries: map[audioKey]audioRetry{k: {uid: k.uid, id: k.id, at: now.Add(time.Minute), written: now.Add(-2 * time.Hour)}},
	}
	if err := walk.acquire(t.Context()); err != nil {
		t.Fatal(err)
	}
	snap, leader, err := walk.start(t.Context(), now, now.Add(-24*time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	// Concurrent SettleAudio clears the key while snap is in flight.
	walk.forgetRetry(k.uid, k.id)
	walk.finish(snap, leader, true, nil)
	walk.release()
	if _, stillPresent := walk.place.retries[k]; stillPresent {
		t.Fatal("expected concurrent forgetRetry tombstone to survive walk.finish")
	}
}

func TestAudioClaimDueRetriesPreserveGlobalOldestFirstOrder(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	_, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,last_result_at,audio_retry_at)
		VALUES
			('owner', 'old-due', 0, 1, 1, 1, '2026-12-27', '2026-12-27 23:00Z'),
			('owner', 'mid-due', 0, 1, 1, 1, '2026-12-27', '2026-12-27 23:00Z'),
			('owner', 'new-retry', 0, 1, 1, 1, '2026-12-27', '2026-12-28 00:01Z');
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,received_at,object_uri,object_generation,result)
		VALUES
			('owner', 'old-due', 'c1', 0, 1, 'complete', '2026-12-15 00:01Z', 'gs://bucket/p1', 7, '{}'),
			('owner', 'mid-due', 'c2', 0, 1, 'complete', '2026-12-15 00:02Z', 'gs://bucket/p2', 7, '{}'),
			('owner', 'new-retry', 'c3', 0, 1, 'complete', '2026-12-15 00:03Z', 'gs://bucket/p3', 7, '{}');`)
	if err != nil {
		t.Fatal(err)
	}
	// Limit 1 claims old-due, pinning p.from at c1 while caching new-retry (written c3 > p.from).
	claims, _, err := s.ClaimAudio(ctx, now, 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "old-due" {
		t.Fatalf("first claim = %+v, err=%v", claims, err)
	}
	// At now+1m, new-retry is due in cache, but mid-due (c2) is older than new-retry (c3) and MUST be claimed first.
	t1 := now.Add(time.Minute)
	claims, _, err = s.ClaimAudio(ctx, t1, 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "mid-due" {
		t.Fatalf("expected mid-due before newer cached retry, got %+v, err=%v", claims, err)
	}
	claims, _, err = s.ClaimAudio(ctx, t1, 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "new-retry" {
		t.Fatalf("expected new-retry next, got %+v, err=%v", claims, err)
	}
}

func TestAudioClaimFallsBackWithoutCoverIndex(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	if _, err := s.pool.Exec(ctx, `DROP INDEX session_audio_age_cover`); err != nil {
		t.Fatal(err)
	}
	// Insert a full page (>256) of purged rows before one live due session.
	// Without session_audio_age_cover, fallback audioPageSQL must still advance p.from across the excluded prefix.
	_, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,last_result_at,audio_retry_at)
		SELECT 'owner', n::text, 0, 1, 1, 1, '2026-12-27',
			CASE WHEN n = 300 THEN '2026-12-27 23:00Z'::timestamptz END
		FROM generate_series(1,300) n;
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,
			state,received_at,object_uri,object_generation,result,staging_purge_at)
		SELECT 'owner', n::text, n::text, 0, 1, 'complete',
			'2026-12-15 00:00Z'::timestamptz + n * interval '1 second', 'gs://bucket/p', 7, '{}',
			CASE WHEN n < 300 THEN '2026-12-27'::timestamptz END
		FROM generate_series(1,300) n;`)
	if err != nil {
		t.Fatal(err)
	}
	budget, cancel := context.WithCancel(ctx)
	cancel()
	// First short call scans 256 purged rows via post-LIMIT fallback and advances p.from.
	claims, more, err := s.claimAudio(ctx, budget, now, 8)
	if err != nil || !more || len(claims) != 0 {
		t.Fatalf("first fallback page = %+v more=%t err=%v", claims, more, err)
	}
	// Second call claims live session 300.
	claims, more, err = s.ClaimAudio(ctx, now, 8)
	if err != nil || more || len(claims) != 1 || claims[0].ID != "300" {
		t.Fatalf("second fallback claim = %+v more=%t err=%v", claims, more, err)
	}
}
