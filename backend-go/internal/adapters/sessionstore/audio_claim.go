package sessionstore

import (
	"context"
	"maps"
	"slices"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// Only times and a small bounded set of passed-over retrying sessions survive a
// claim. Remembering passed-over retries lets due retries be leased directly via
// sessions_pkey instead of rewinding p.from back over settled/skipped prefixes.
type audioPlace struct {
	from, expires      time.Time
	retryFrom, retryAt time.Time
	retries            map[audioKey]audioRetry
}

type audioWalk struct {
	mu             sync.Mutex
	place, pending audioPlace
	refreshing     chan struct{}
	claiming       chan struct{}
	forgotten      map[audioKey]struct{}
	coverReady     bool
	coverChecked   time.Time
}

const (
	audioPlaceLife    = time.Hour
	audioClaimBudget  = time.Second
	audioSkipPageSize = 1024
)

// acquire serializes ClaimAudio walks per workerd replica so concurrent saver
// pods do not redundantly scan the same cold age-index prefix in parallel.
func (w *audioWalk) acquire(ctx context.Context) error {
	w.mu.Lock()
	for w.claiming != nil {
		done := w.claiming
		w.mu.Unlock()
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-done:
			w.mu.Lock()
		}
	}
	w.claiming = make(chan struct{})
	clear(w.forgotten)
	w.mu.Unlock()
	return nil
}

func (w *audioWalk) release() {
	w.mu.Lock()
	close(w.claiming)
	w.claiming = nil
	w.mu.Unlock()
}

// audioFloor is the write time of the oldest copy the bucket can still hold under the longest Delete rule
// that workerd and apid accept (batchobjects.CheckStagingLifecycle). Older rows keep their
// object name and stay in the age index. Reading past them would use up the budget of every fresh walk.
func audioFloor(now time.Time) time.Time {
	age := 21 * 24 * time.Hour
	if !now.Before(time.Date(2027, 1, 27, 0, 0, 0, 0, time.UTC)) {
		age = 7 * 24 * time.Hour
	}
	return now.Add(-age)
}

// Start the next full walk early. Only its leader reads the settled prefix.
// Concurrent claims can keep using the last walk until its hard expiry.
func (w *audioWalk) start(ctx context.Context, now, floor time.Time) (audioPlace, bool, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	for {
		p := w.place
		if !now.Before(p.expires.Add(-time.Minute)) && w.refreshing == nil {
			w.refreshing = make(chan struct{})
			p = w.pending
			if !now.Before(p.expires) {
				p = audioPlace{from: floor, expires: now.Add(audioPlaceLife)}
			} else {
				p = p.clone()
			}
			p.rewind(now)
			return p, true, nil
		}
		if now.Before(p.expires) {
			p = p.clone()
			p.rewind(now)
			return p, false, nil
		}
		done := w.refreshing
		w.mu.Unlock()
		select {
		case <-ctx.Done():
			w.mu.Lock()
			return audioPlace{}, false, ctx.Err()
		case <-done:
			w.mu.Lock()
		}
	}
}

func (p *audioPlace) clone() audioPlace {
	out := *p
	if len(p.retries) == 0 {
		out.retries = nil
		return out
	}
	out.retries = maps.Clone(p.retries)
	return out
}

func (p *audioPlace) rewind(now time.Time) {
	if !p.retryAt.IsZero() && !now.Before(p.retryAt) {
		if p.retryFrom.Before(p.from) {
			p.from = p.retryFrom
		}
		p.retryFrom, p.retryAt = time.Time{}, time.Time{}
	}
}

func (w *audioWalk) finish(p audioPlace, leader, complete bool, err error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	for k := range w.forgotten {
		delete(p.retries, k)
	}
	clear(w.forgotten)
	if leader {
		close(w.refreshing)
		w.refreshing = nil
		if err == nil && !complete {
			w.pending = p
			return
		}
		if err == nil {
			w.pending = audioPlace{}
		}
	}
	// A follower of the previous walk must never overwrite a refresh.
	if err == nil && (leader || p.expires.Equal(w.place.expires)) {
		w.place = p
	}
}

// ClaimAudio leases the oldest published unsaved copies. More asks the saver
// to resume a partial walk promptly, even if it has no leases yet.
func (s *Store) ClaimAudio(ctx context.Context, now time.Time, limit int) ([]AudioTarget, bool, error) {
	budget, cancel := context.WithTimeout(ctx, audioClaimBudget)
	defer cancel()
	return s.claimAudio(ctx, budget, now, limit)
}

func (s *Store) claimAudio(ctx, budget context.Context, now time.Time, limit int) ([]AudioTarget, bool, error) {
	if limit == 0 {
		return nil, false, nil
	}
	if err := s.audioWalk.acquire(budget); err != nil {
		// Another claim walk owns this pod's DB I/O budget; retry once it checkpoints.
		return nil, true, ctx.Err()
	}
	defer s.audioWalk.release()
	floor := audioFloor(now)
	p, leader, err := s.audioWalk.start(budget, now, floor)
	if err != nil {
		// Another cold walk owns the prefix. Retry once it can checkpoint.
		return nil, true, ctx.Err()
	}
	if p.from.Before(floor) {
		p.from = floor
	}
	var claims []AudioTarget
	var more bool
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		useCover, coverErr := s.audioWalk.hasCoverIndex(ctx, tx, now)
		if coverErr != nil {
			return coverErr
		}
		var walkErr error
		claims, more, walkErr = p.claim(ctx, tx, now, floor, limit, useCover, budget.Done())
		return walkErr
	})
	s.audioWalk.finish(p, leader, !more, err)
	if err != nil {
		return nil, false, err
	}
	return claims, more, nil
}

func audioHorizon(now time.Time) time.Time {
	horizon := now.Add(10 * 24 * time.Hour)
	age := 14 * 24 * time.Hour
	if !horizon.Before(time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC)) {
		age = 7 * 24 * time.Hour
	}
	return horizon.Add(-age)
}

const audioCoverValidSQL = `SELECT EXISTS (
	SELECT FROM pg_index i
	JOIN pg_class c ON c.oid = i.indexrelid
	JOIN pg_am am ON am.oid = c.relam
	WHERE i.indexrelid = to_regclass('session_audio_age_cover')
		AND i.indrelid = 'session_chunks'::regclass
		AND am.amname = 'btree'
		AND i.indisvalid AND i.indisready
		AND i.indnkeyatts = 1 AND i.indnatts = 6
)`

// hasCoverIndex probes pg_index at most once per minute so workerd keeps the
// bounded post-LIMIT fallback query while 030_audio_age_cover.sql is absent
// and switches automatically to the Index-Only Scan once the concurrent build
// completes without requiring a restart.
func (w *audioWalk) hasCoverIndex(ctx context.Context, tx pgx.Tx, now time.Time) (bool, error) {
	w.mu.Lock()
	checked, ready := w.coverChecked, w.coverReady
	w.mu.Unlock()
	if !checked.IsZero() && now.Sub(checked) < time.Minute && !now.Before(checked) {
		return ready, nil
	}
	var valid bool
	if err := tx.QueryRow(ctx, audioCoverValidSQL).Scan(&valid); err != nil {
		return false, err
	}
	w.mu.Lock()
	w.coverReady = valid
	w.coverChecked = now
	w.mu.Unlock()
	return valid, nil
}

const audioPageTailSQL = `, waiting AS MATERIALIZED (
	SELECT r.uid,r.session_id,s.audio_retry_at,
		CASE WHEN r.latest<=s.flushed THEN r.oldest ELSE
			(SELECT min(age) FROM unnest(r.ages,r.revisions) p(age,rev) WHERE rev<=s.flushed) END AS written
	FROM recordings r CROSS JOIN LATERAL (
		SELECT flushed,audio_retry_at FROM sessions s
		WHERE uid=r.uid AND session_id=r.session_id AND deleted_at IS NULL AND ` + storesAudio + `
		LIMIT 1
	) s WHERE s.audio_retry_at<$4
)
SELECT max(written),count(*)<$2,
	(SELECT min(written) FROM waiting WHERE audio_retry_at>$3),
	(SELECT min(audio_retry_at) FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL),
	ARRAY(SELECT uid FROM waiting WHERE audio_retry_at<=$3 AND written IS NOT NULL ORDER BY written,uid,session_id),
	ARRAY(SELECT session_id FROM waiting WHERE audio_retry_at<=$3 AND written IS NOT NULL ORDER BY written,uid,session_id),
	(SELECT min(written) FROM waiting WHERE audio_retry_at<=$3),
	ARRAY(SELECT uid FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL ORDER BY written,uid,session_id LIMIT 128),
	ARRAY(SELECT session_id FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL ORDER BY written,uid,session_id LIMIT 128),
	ARRAY(SELECT audio_retry_at FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL ORDER BY written,uid,session_id LIMIT 128),
	ARRAY(SELECT written FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL ORDER BY written,uid,session_id LIMIT 128)
FROM pieces`

// Fallback when session_audio_age_cover is not installed or not valid. The older session_audio_age,
// which such an installation still has (migration 032 refuses to drop it), includes purged and phone-retry-blocked rows, so filter them *after* LIMIT so
// even a page made entirely of them advances p.from.
const audioPageSQL = `WITH pieces AS MATERIALIZED (
	SELECT c.uid,c.session_id,COALESCE(c.result_revision,0) AS revision,` + copyWritten + ` AS written,
		c.staging_purge_at IS NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false) AS usable
	FROM session_chunks c
	WHERE c.state='complete' AND c.result IS NOT NULL AND c.object_uri IS NOT NULL
		AND ` + unsettledAudio + ` AND ` + copyWritten + ` >= $1
	ORDER BY written FETCH FIRST $2 ROWS WITH TIES
), recordings AS (
	SELECT uid,session_id,min(written) AS oldest,max(revision) AS latest,
		array_agg(written) AS ages,array_agg(revision) AS revisions
	FROM pieces WHERE usable GROUP BY uid,session_id
)` + audioPageTailSQL

// Covering Index-Only Scan query used once session_audio_age_cover is valid:
// purged and phone-retry-blocked rows are excluded by the index predicate and
// all selected columns are covered by INCLUDE, avoiding session_chunks heap fetches.
const audioPageCoverSQL = `WITH pieces AS MATERIALIZED (
	SELECT c.uid,c.session_id,COALESCE(c.result_revision,0) AS revision,` + copyWritten + ` AS written
	FROM session_chunks c
	WHERE c.state='complete' AND c.result IS NOT NULL AND c.object_uri IS NOT NULL
		AND c.staging_purge_at IS NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)
		AND ` + unsettledAudio + ` AND ` + copyWritten + ` >= $1
	ORDER BY written FETCH FIRST $2 ROWS WITH TIES
), recordings AS (
	SELECT uid,session_id,min(written) AS oldest,max(revision) AS latest,
		array_agg(written) AS ages,array_agg(revision) AS revisions
	FROM pieces GROUP BY uid,session_id
)` + audioPageTailSQL

type audioPage struct {
	last, retryFrom, retryAt, first *time.Time
	done                            bool
	owners, ids                     []string
	retryOwners, retryIDs           []string
	retryAts, retryWrittens         []time.Time
}

func (p *audioPlace) advance(page audioPage) {
	if page.retryAt != nil && !p.recordRetries(page) {
		if p.retryAt.IsZero() || page.retryAt.Before(p.retryAt) {
			p.retryAt = *page.retryAt
		}
		if p.retryFrom.IsZero() || page.retryFrom.Before(p.retryFrom) {
			p.retryFrom = *page.retryFrom
		}
	}
	if page.first != nil {
		p.from = *page.first
	} else if page.last != nil {
		p.from = page.last.Add(time.Microsecond)
	}
}

func (p *audioPlace) readPage(ctx context.Context, tx pgx.Tx, from time.Time, size int, now time.Time, useCover bool) (audioPage, error) {
	query := audioPageSQL
	if useCover {
		query = audioPageCoverSQL
	}
	var page audioPage
	err := tx.QueryRow(ctx, query, from, size, now, p.expires).Scan(
		&page.last, &page.done, &page.retryFrom, &page.retryAt,
		&page.owners, &page.ids, &page.first,
		&page.retryOwners, &page.retryIDs, &page.retryAts, &page.retryWrittens,
	)
	return page, err
}

func stopped(stop <-chan struct{}) bool {
	select {
	case <-stop:
		return true
	default:
		return false
	}
}

func (page audioPage) claimFromPage(ctx context.Context, tx pgx.Tx, now, floor time.Time, need int, reserve bool) ([]AudioTarget, int, bool, error) {
	if page.first == nil {
		return nil, audioSkipPageSize, reserve, nil
	}
	reserve = reserve && page.first.After(audioHorizon(now))
	batch, err := page.take(ctx, tx, now, floor, need, reserve)
	if err != nil {
		return nil, 256, reserve, err
	}
	return batch, 256, reserve && !hasRecentAudio(batch, now), nil
}

// Between pages, check the soft budget independently of the route's hard
// deadline. A short call commits the leases it already took.
func (p *audioPlace) claim(ctx context.Context, tx pgx.Tx, now, floor time.Time, limit int, useCover bool, stop <-chan struct{}) ([]AudioTarget, bool, error) {
	claims, err := p.claimDueRetries(ctx, tx, now, limit)
	if err != nil || len(claims) == limit {
		return claims, false, err
	}
	start, from, pinned := p.from, p.from, false
	size, reserve := 256, limit > 1
	for {
		page, pageErr := p.readPage(ctx, tx, from, size, now, useCover)
		if pageErr != nil {
			return nil, false, pageErr
		}
		if !pinned {
			p.advance(page)
			pinned = page.first != nil
		}
		batch, nextSize, nextReserve, takeErr := page.claimFromPage(ctx, tx, now, floor, limit-len(claims), reserve)
		if takeErr != nil {
			return nil, false, takeErr
		}
		claims, size, reserve = append(claims, batch...), nextSize, nextReserve
		if len(claims) == limit {
			return claims, false, nil
		}
		if stopped(stop) {
			// A locked row can pin the same page across calls.
			return claims, len(claims) > 0 || p.from.After(start), nil
		}
		if page.done {
			listing, listingErr := leaseAudio(ctx, tx, now, limit-len(claims), listingAudioSQL, floor)
			return append(claims, listing...), false, listingErr
		}
		from = page.last.Add(time.Microsecond)
	}
}

func hasRecentAudio(claims []AudioTarget, now time.Time) bool {
	since := now.Add(-24 * time.Hour)
	return slices.ContainsFunc(claims, func(c AudioTarget) bool { return !c.Published.Before(since) })
}

// Take the first slots in order. Only if none was recent may the last
// slot go to a recent recording from outside this page.
func (page audioPage) take(ctx context.Context, tx pgx.Tx, now, floor time.Time, limit int, reserve bool) ([]AudioTarget, error) {
	if !reserve {
		return leaseAudio(ctx, tx, now, limit, claimAudioSQL, page.owners, page.ids)
	}
	first, err := leaseAudio(ctx, tx, now, limit-1, claimAudioSQL, page.owners, page.ids)
	if err != nil || len(first) < limit-1 {
		return first, err
	}
	if !hasRecentAudio(first, now) {
		recent, recentErr := leaseAudio(ctx, tx, now, 1, recentAudioSQL, floor, now.Add(-24*time.Hour), page.owners, page.ids)
		if recentErr != nil || len(recent) > 0 {
			return append(first, recent...), recentErr
		}
	}
	last, err := leaseAudio(ctx, tx, now, 1, claimAudioSQL, page.owners, page.ids)
	return append(first, last...), err
}

// Recheck eligibility on the locked row. The lateral lookup stops as
// soon as the requested number of distinct, unlocked sessions is found.
const claimAudioSQL = `WITH due AS (
	SELECT s.uid,s.session_id,p.ord AS priority
	FROM unnest($4::text[],$5::text[]) WITH ORDINALITY p(uid,session_id,ord)
	CROSS JOIN LATERAL (
		SELECT uid,session_id FROM sessions s
		WHERE uid=p.uid AND session_id=p.session_id AND audio_retry_at<=$1 AND deleted_at IS NULL
			AND ` + storesAudio + `
		LIMIT 1 FOR NO KEY UPDATE SKIP LOCKED
	) s
	ORDER BY p.ord LIMIT $2
)` + leaseAudioSQL

// The recent slot and the listing pass must agree with the age walk about
// which names still refer to a copy.
const retainedAudio = unsavedAudio + ` AND ` + copyWritten + ` >= $4`

// There is no index on publication time for flushed sessions. Prefer a
// recent publication on this age page, then check the newest retry marks.
// A preference must never turn into a scan of the entire due queue.
const recentAudioSQL = `WITH newest AS MATERIALIZED (
	SELECT uid,session_id FROM sessions
	WHERE audio_retry_at<=$1 AND deleted_at IS NULL
	ORDER BY audio_retry_at DESC LIMIT 256
), candidates AS (
	SELECT uid,session_id,ord FROM unnest($6::text[],$7::text[]) WITH ORDINALITY p(uid,session_id,ord)
	UNION ALL SELECT uid,session_id,NULL FROM newest
), due AS (
	SELECT s.uid,s.session_id,candidates.ord AS priority FROM candidates JOIN sessions s USING(uid,session_id)
	WHERE s.audio_retry_at<=$1 AND s.deleted_at IS NULL AND COALESCE(s.last_result_at,s.last_chunk_at)>=$5
		AND ` + storesAudio + `
		AND EXISTS (SELECT FROM session_chunks c WHERE ` + retainedAudio + ` OFFSET 0)
	ORDER BY priority LIMIT $2 FOR NO KEY UPDATE OF s SKIP LOCKED
)` + leaseAudioSQL

// Only after exhausting staged copies may a lost listing be offered again,
// or a session whose copies are all gone.
// Bound the sibling checks too: old copies could have been marked behind us.
const listingAudioSQL = `WITH marked AS MATERIALIZED (
	SELECT uid,session_id,audio_retry_at,flushed FROM sessions s
	WHERE audio_retry_at<=$1 AND deleted_at IS NULL AND ` + storesAudio + `
	ORDER BY audio_retry_at LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
), due AS (
	SELECT s.uid,s.session_id,s.audio_retry_at AS priority
	FROM marked s
	WHERE NOT EXISTS (SELECT FROM session_chunks c WHERE ` + retainedAudio + ` OFFSET 0)
)` + leaseAudioSQL
