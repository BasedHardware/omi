package sessionstore

import (
	"context"
	"slices"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// Only times survive a claim. The lower bound is inclusive: even a session
// SKIP LOCKED passed over can be next. Passing a future lease records both
// the oldest copy to revisit and the earliest time to revisit it.
type audioPlace struct {
	from, expires      time.Time
	retryFrom, retryAt time.Time
}

type audioWalk struct {
	mu             sync.Mutex
	place, pending audioPlace
	refreshing     chan struct{}
}

const audioPlaceLife = time.Hour

// audioFloor is the write time of the oldest copy the bucket can still hold. Older rows keep their
// object name and stay in the age index. Reading past them would use up the budget of every fresh walk.
func audioFloor(now time.Time) time.Time {
	age := 14 * 24 * time.Hour
	if !now.Before(time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC)) {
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
			}
			p.rewind(now)
			return p, true, nil
		}
		if now.Before(p.expires) {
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
	budget, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	return s.claimAudio(ctx, budget, now, limit)
}

func (s *Store) claimAudio(ctx, budget context.Context, now time.Time, limit int) ([]AudioTarget, bool, error) {
	if limit == 0 {
		return nil, false, nil
	}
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
		var walkErr error
		claims, more, walkErr = p.claim(ctx, tx, now, floor, s.AudioSince, limit, budget.Done())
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

// Leave the retry mark alone while the owner has storage off.
const ownerKeepsAudio = `NOT EXISTS (SELECT FROM session_owner_privacy o
	WHERE o.uid=s.uid AND (o.refused OR o.deleting OR o.purge_staging))`

// The age index includes deleted names, purged and blocked pieces. Apply those filters
// *after* LIMIT so even a page made entirely of them advances. The index has
// no tiebreaker, so finish a timestamp before moving past it.
const audioPageSQL = `WITH pieces AS MATERIALIZED (
	SELECT c.uid,c.session_id,COALESCE(c.result_revision,0) AS revision,` + copyWritten + ` AS written,c.settled_at,
		c.staging_purge_at IS NULL AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false) AS usable
	FROM session_chunks c
	WHERE c.state='complete' AND c.result IS NOT NULL AND c.object_uri IS NOT NULL
		AND ` + unsettledAudio + ` AND ` + copyWritten + ` >= $1
	ORDER BY written FETCH FIRST $2 ROWS WITH TIES
), recordings AS (
	SELECT uid,session_id,min(written) AS oldest,max(revision) AS latest,
		array_agg(written) AS ages,array_agg(revision) AS revisions
	FROM pieces WHERE usable AND (written >= $5 OR settled_at >= $5) GROUP BY uid,session_id
), waiting AS MATERIALIZED (
	SELECT r.uid,r.session_id,s.audio_retry_at,
		CASE WHEN r.latest<=s.flushed THEN r.oldest ELSE
			(SELECT min(age) FROM unnest(r.ages,r.revisions) p(age,rev) WHERE rev<=s.flushed) END AS written
	FROM recordings r CROSS JOIN LATERAL (
		SELECT flushed,audio_retry_at FROM sessions s
		WHERE uid=r.uid AND session_id=r.session_id AND deleted_at IS NULL AND ` + ownerKeepsAudio + `
		LIMIT 1
	) s WHERE s.audio_retry_at<$4
)
SELECT max(written),count(*)<$2,
	(SELECT min(written) FROM waiting WHERE audio_retry_at>$3),
	(SELECT min(audio_retry_at) FROM waiting WHERE audio_retry_at>$3 AND written IS NOT NULL),
	ARRAY(SELECT uid FROM waiting WHERE audio_retry_at<=$3 AND written IS NOT NULL ORDER BY written,uid,session_id),
	ARRAY(SELECT session_id FROM waiting WHERE audio_retry_at<=$3 AND written IS NOT NULL ORDER BY written,uid,session_id),
	(SELECT min(written) FROM waiting WHERE audio_retry_at<=$3)
FROM pieces`

type audioPage struct {
	last, retryFrom, retryAt, first *time.Time
	done                            bool
	owners, ids                     []string
}

func (p *audioPlace) advance(page audioPage) {
	if page.retryAt != nil {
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

// Between pages, check the soft budget independently of the route's hard
// deadline. A short call commits the leases it already took.
func (p *audioPlace) claim(ctx context.Context, tx pgx.Tx, now, floor, since time.Time, limit int, stop <-chan struct{}) ([]AudioTarget, bool, error) {
	var claims []AudioTarget
	start, from, pinned := p.from, p.from, false
	size := 256
	reserve := limit > 1
	for {
		var page audioPage
		err := tx.QueryRow(ctx, audioPageSQL, from, size, now, p.expires, since).Scan(&page.last, &page.done, &page.retryFrom, &page.retryAt, &page.owners, &page.ids, &page.first)
		if err != nil {
			return nil, false, err
		}
		if !pinned {
			p.advance(page)
			pinned = page.first != nil
		}
		size = 8192
		if page.first != nil {
			size = 256
			reserve = reserve && page.first.After(audioHorizon(now))
			batch, takeErr := page.take(ctx, tx, now, floor, since, limit-len(claims), reserve)
			if takeErr != nil {
				return nil, false, takeErr
			}
			claims = append(claims, batch...)
			reserve = reserve && !hasRecentAudio(batch, now)
		}
		if len(claims) == limit {
			return claims, false, nil
		}
		select {
		case <-stop:
			// A locked row can pin the same page across calls.
			return claims, len(claims) > 0 || p.from.After(start), nil
		default:
		}
		if page.done {
			listing, listingErr := leaseAudio(ctx, tx, now, limit-len(claims), listingAudioSQL, floor, since)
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
func (page audioPage) take(ctx context.Context, tx pgx.Tx, now, floor, since time.Time, limit int, reserve bool) ([]AudioTarget, error) {
	if !reserve {
		return leaseAudio(ctx, tx, now, limit, claimAudioSQL, page.owners, page.ids)
	}
	first, err := leaseAudio(ctx, tx, now, limit-1, claimAudioSQL, page.owners, page.ids)
	if err != nil || len(first) < limit-1 {
		return first, err
	}
	if !hasRecentAudio(first, now) {
		recent, recentErr := leaseAudio(ctx, tx, now, 1, recentAudioSQL, floor, since, now.Add(-24*time.Hour), page.owners, page.ids)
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
			AND ` + ownerKeepsAudio + `
		LIMIT 1 FOR NO KEY UPDATE SKIP LOCKED
	) s
	ORDER BY p.ord LIMIT $2
)` + leaseAudioSQL

// The recent slot and the listing pass must agree with the age walk about
// which names still refer to a copy.
const retainedAudio = unsavedAudio + ` AND ` + copyWritten + ` >= $4 AND (` + copyWritten + ` >= $5 OR c.settled_at >= $5)`

// There is no index on publication time for flushed sessions. Prefer a
// recent publication on this age page, then check the newest retry marks.
// A preference must never turn into a scan of the entire due queue.
const recentAudioSQL = `WITH newest AS MATERIALIZED (
	SELECT uid,session_id FROM sessions
	WHERE audio_retry_at<=$1 AND deleted_at IS NULL
	ORDER BY audio_retry_at DESC LIMIT 256
), candidates AS (
	SELECT uid,session_id,ord FROM unnest($7::text[],$8::text[]) WITH ORDINALITY p(uid,session_id,ord)
	UNION ALL SELECT uid,session_id,NULL FROM newest
), due AS (
	SELECT s.uid,s.session_id,candidates.ord AS priority FROM candidates JOIN sessions s USING(uid,session_id)
	WHERE s.audio_retry_at<=$1 AND s.deleted_at IS NULL AND COALESCE(s.last_result_at,s.last_chunk_at)>=$6
		AND ` + ownerKeepsAudio + `
		AND EXISTS (SELECT FROM session_chunks c WHERE ` + retainedAudio + ` OFFSET 0)
	ORDER BY priority LIMIT $2 FOR NO KEY UPDATE OF s SKIP LOCKED
)` + leaseAudioSQL

// Only after exhausting staged copies may a lost listing be offered again,
// or a session whose copies are all gone.
// Bound the sibling checks too: old copies could have been marked behind us.
const listingAudioSQL = `WITH marked AS MATERIALIZED (
	SELECT uid,session_id,audio_retry_at,flushed FROM sessions s
	WHERE audio_retry_at<=$1 AND deleted_at IS NULL AND ` + ownerKeepsAudio + `
	ORDER BY audio_retry_at LIMIT $2 FOR NO KEY UPDATE SKIP LOCKED
), due AS (
	SELECT s.uid,s.session_id,s.audio_retry_at AS priority
	FROM marked s
	WHERE NOT EXISTS (SELECT FROM session_chunks c WHERE ` + retainedAudio + ` OFFSET 0)
)` + leaseAudioSQL
