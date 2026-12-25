package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"slices"
	"sort"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CoverReleaseSeconds bounds the audio one covered release makes claimable, so
// that one owner's backlog cannot crowd out new recordings. The rest stays held
// or stored for the next call.
const CoverReleaseSeconds = 8 * 3600.0

// copyChecks is how many expired chunks' copies one storage call looks up. It
// bounds a release to a few rounds of small reads, inside the route's five seconds.
const copyChecks = 512

// oldChecks is how many old expired chunks one release considers, latest copy first.
// Only a hold keeps an old copy, so nearly all of an owner's old rows name one that
// is gone, and they must cost neither the query nor the bucket more each month.
const oldChecks = 2 * copyChecks

// copyWritten is when an expired chunk's stored copy was written. A GCS generation
// is that time: earlier than admission when a copy is reused, later when a new
// upload replaced it.
const copyWritten = `(CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END)`

// oldCopy says the bucket's age rule is about to delete an expired chunk's stored
// copy, or already has. The bucket's 14-day rule returns to 7 days by January 5,
// 14:00 UTC (deploy/workerd/README.md), and so does this.
const oldCopy = `(` + copyWritten + `<=statement_timestamp()-
  CASE WHEN statement_timestamp()<'2027-01-05 14:00:00+00'::timestamptz THEN interval '13 days 20 hours' ELSE interval '6 days 20 hours' END)`

// guessedTime marks audio whose recording time the phone estimated. Sent again, it
// gets another estimate, so its time cannot show whether it was already transcribed.
const guessedTime = `COALESCE((c.metadata->>'untrusted_capture')::boolean,false)`

// erasedTime says a deleted recording's time meets an expired chunk's. The deletion
// removed that recording's rows, so nothing else shows that the chunk may be another
// cut of it. A new upload of that time is refused the same way (pg.SessionCaptureBlocked,
// within session.CaptureGap).
const erasedTime = `EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id<>''
 AND (p.fenced_at IS NULL AND (p.capture_start_s IS NULL OR p.capture_end_s IS NULL)
  OR p.capture_start_s<=c.capture_end_s+120 AND p.capture_end_s>=c.capture_start_s-120))`

// sealFrom is one owner's sealed epochs, and whether Go still has work of them. It
// is read once for a query: the same for every chunk, it walks the owner's chunks.
const sealFrom = `SELECT e.uid,e.sealed_through,EXISTS (SELECT FROM session_chunks o WHERE o.uid=e.uid AND o.state IN ('pending','reserved')
  AND COALESCE((o.metadata->>'engine_epoch')::bigint,1)<=e.sealed_through) AS open FROM session_engine_seals e`

// expiredFence keeps an expired chunk closed when an owner privacy purge began after
// its upload, or once a handback to Python could have finished. A sealed epoch is
// still Go's while one of its chunks is unsettled, and when Go itself took every
// epoch since: a handback gives the next one to Python (batch_engine_pin.py). It
// reads the query's own seal (sealFrom).
const expiredFence = `(c.kind='external_upload'
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
  AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))
 AND NOT ` + erasedTime + `
 AND NOT EXISTS (SELECT FROM seal e WHERE e.uid=c.uid AND NOT e.open
  AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1)
  AND (` + guessedTime + ` OR EXISTS (
   SELECT FROM generate_series(COALESCE((c.metadata->>'engine_epoch')::bigint,1)+1,e.sealed_through+1) AS later(epoch)
   WHERE NOT EXISTS (SELECT FROM session_external_receipts r WHERE r.uid=e.uid AND r.committed AND r.epoch=later.epoch)))))`

// coverable is a held or expired chunk a covered owner may have transcribed. A
// deleted, refused or retained recording is never one.
const coverable = `NOT ` + byokChunk + ` AND ((c.state='pending' AND ` + parkedChunk + `) OR (` + expiredHold + ` AND ` + expiredFence + `))
 AND ` + visibleSession + ` AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
  AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))`

const ownerCoverable = ` FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND t.entitlement_check_at IS NULL AND ` + coverable

// Oldest first, so a finite allowance pays for the audio closest to deletion.
const oldestFirst = ` ORDER BY c.capture_start_s,c.chunk_key`

const ownerSeal = `seal AS MATERIALIZED (` + sealFrom + ` WHERE e.uid=$1)`

// expiredSQL lists the owner's expired chunks whose copy may still be read: every one
// with a recent copy, oldest first, then the latest $2 old ones. An old copy counts
// only with a time that shows whether it was sent again. The rows are chosen before
// the fences, which cost the most.
const expiredSQL = `WITH ` + ownerSeal + `, stored AS MATERIALIZED (
 (SELECT c.chunk_key FROM session_chunks c WHERE c.uid=$1 AND ` + expiredHold + ` AND NOT ` + oldCopy + `)
 UNION ALL (SELECT c.chunk_key FROM session_chunks c WHERE c.uid=$1 AND ` + expiredHold + ` AND ` + oldCopy + ` AND NOT ` + guessedTime + `
  ORDER BY ` + copyWritten + ` DESC,c.chunk_key LIMIT $2))
 SELECT c.chunk_key,c.object_uri,c.object_generation,` + oldCopy + ` AS old,c.capture_start_s,c.capture_end_s,COALESCE(c.metadata->>'source','')` +
	ownerCoverable + ` AND c.state='failed' AND c.chunk_key=ANY(ARRAY(SELECT chunk_key FROM stored))
 ORDER BY old,CASE WHEN ` + oldCopy + ` THEN ` + copyWritten + ` END DESC,c.capture_start_s,c.chunk_key`

// coveredSQL locks the held chunks and those of the expired ones in $2, whose copy
// was found.
const coveredSQL = `WITH ` + ownerSeal + `
 SELECT c.chunk_key,c.state='failed',c.capture_start_s,c.capture_end_s,COALESCE(c.metadata->>'source',''),COALESCE(c.object_generation,0)` +
	ownerCoverable + ` AND (c.state='pending' OR c.chunk_key=ANY($2))` + oldestFirst + ` FOR UPDATE OF c`

// transcribedSQL lists the time the owner's other audio covers for each kind of
// source, merged and in order: what is transcribed, silent or still going to be. A
// phone and a pendant may record the same time, and neither replaces the other.
const transcribedSQL = `SELECT o.source,lower(r)::float8,upper(r)::float8 FROM (
 SELECT COALESCE(metadata->>'source','') AS source,range_agg(numrange(capture_start_s::numeric,capture_end_s::numeric)) AS spans
 FROM session_chunks WHERE uid=$1 AND state<>'failed' AND capture_end_s>capture_start_s GROUP BY 1) o, unnest(o.spans) r ORDER BY 1,2`

// An expired chunk counts as a recording the phone cut differently and sent again
// once other audio covers more than sentAgainShare of it, or more than
// sentAgainSeconds: a tenth of a long chunk is minutes transcribed and charged twice.
// Neighbouring chunks overlap by a second at most, with rare exceptions.
const (
	sentAgainShare   = 0.1
	sentAgainSeconds = 2.0
)

// releaseCoveredSQL returns the picked chunks to work at their paced start. A
// reopened chunk's session may have closed as empty when the hold ran out. A
// finite release is tagged as an admission under the claim is, so settling gives
// back what a chunk did not use. Days of held speech are not today's, so they stop
// counting as fresh: fair use would judge an owner who has just paid by them.
const releaseCoveredSQL = `WITH picked AS (
 SELECT c.chunk_key,c.session_id,c.state='failed' AS expired,r.after
 FROM unnest($2::text[],$3::float8[]) AS r(chunk_key,after) JOIN session_chunks c ON c.uid=$1 AND c.chunk_key=r.chunk_key
 ), reopened AS (
 UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
 WHERE uid=$1 AND session_id IN (SELECT session_id FROM picked WHERE expired))
 UPDATE session_chunks c SET state='pending',settled_at=NULL,allowance_deadline=NULL,
 ready_at=statement_timestamp()+p.after*interval '1 second',
 metadata=(COALESCE(c.metadata,'{}'::jsonb)-'fresh')
  ||CASE WHEN $4::bigint>0 THEN jsonb_build_object('paid_until',$4::bigint) ELSE '{}'::jsonb END
  ||CASE WHEN $5::text<>'' THEN jsonb_build_object('free_period',$5::text,'free_reserved',c.capture_end_s-c.capture_start_s) ELSE '{}'::jsonb END
 FROM picked p WHERE c.uid=$1 AND c.chunk_key=p.chunk_key AND c.state IN ('pending','failed')`

// stagedCopy names one stored copy of a chunk's audio.
type stagedCopy struct {
	key        session.IdempotencyKey
	generation int64
}

// expiredCopies is what a release learned about the owner's expired chunks before it
// took any lock.
type expiredCopies struct {
	found map[stagedCopy]bool
	keys  []string // of the found copies
	// gone have no copy a worker will be able to read, again were sent again, and
	// waiting were not looked up in this call.
	gone, again, waiting int64
}

// expiredCopies looks up the stored copies of the owner's expired chunks. A row can
// name a copy that is gone: a new upload replaced it and was then refused, or the
// bucket deleted it. An old copy counts only under a hold, which the bucket's age
// rule skips. Chunks that were sent again are not looked up. It stops after the
// first batch that found a copy, so missing ones never hide the rest.
func (s *Store) expiredCopies(ctx context.Context, a queue.Admitting) (expiredCopies, error) {
	out := expiredCopies{found: make(map[stagedCopy]bool)}
	done, err := otherAudio(ctx, s.pool, a.Tenant())
	if err != nil {
		return out, err
	}
	rows, err := s.pool.Query(ctx, expiredSQL, a.Tenant(), oldChecks)
	if err != nil {
		return out, err
	}
	var chunks []session.Chunk
	old := make(map[session.IdempotencyKey]bool)
	var c session.Chunk
	var aged bool
	var source string
	var at span
	if _, err = pgx.ForEachRow(rows, []any{&c.Key, &c.Object.URI, &c.Object.Generation, &aged, &at.Start, &at.End, &source}, func() error {
		if at.sentAgain(done[source], 0) {
			out.again++
			return nil
		}
		chunks, old[c.Key] = append(chunks, c), aged
		return nil
	}); err != nil {
		return out, err
	}
	out.waiting = int64(len(chunks))
	for batch := range slices.Chunk(chunks, copyChecks) {
		stored, err := s.Copies.Stored(ctx, a, batch)
		if err != nil {
			return out, err
		}
		for i, c := range batch {
			if stored[i].Found && (stored[i].Held || !old[c.Key]) {
				out.found[stagedCopy{c.Key, c.Object.Generation}] = true
				out.keys = append(out.keys, string(c.Key))
			}
		}
		out.waiting -= int64(len(batch))
		if len(out.keys) > 0 {
			break
		}
	}
	out.gone = int64(len(chunks)) - out.waiting - int64(len(out.keys))
	return out, nil
}

// coverPick is what one release returns to work, oldest first, each with its delay.
type coverPick struct {
	keys  []string
	after []float64
}

// span is a stretch of capture time in seconds.
type span struct{ Start, End float64 }

// covered is how much of c is in done, which is merged and in order, or before
// picked, the end of the chunks picked so far. They start no later than c does.
func (c span) covered(done []span, picked float64) float64 {
	from := min(max(c.Start, picked), c.End)
	total := from - c.Start
	first := sort.Search(len(done), func(i int) bool { return done[i].End > from })
	for _, d := range done[first:] {
		if d.Start >= c.End {
			break
		}
		total += min(d.End, c.End) - max(d.Start, from)
	}
	return total
}

func (c span) sentAgain(done []span, picked float64) bool {
	return c.covered(done, picked) > min(sentAgainShare*(c.End-c.Start), sentAgainSeconds)
}

// otherAudio reads the time the owner's other audio covers, by source.
func otherAudio(ctx context.Context, db interface {
	Query(context.Context, string, ...any) (pgx.Rows, error)
}, uid string) (map[string][]span, error) {
	rows, err := db.Query(ctx, transcribedSQL, uid)
	if err != nil {
		return nil, err
	}
	var source string
	var d span
	done := make(map[string][]span)
	_, err = pgx.ForEachRow(rows, []any{&source, &d.Start, &d.End}, func() error {
		done[source] = append(done[source], d)
		return nil
	})
	return done, err
}

// pickCovered locks what the owner's cover may release and picks up to limit
// seconds of it, oldest first. The rest is only counted. An expired chunk is picked
// only while its row names the copy that was found, and once: one that other audio
// covers was sent again and stays closed.
func pickCovered(ctx context.Context, tx pgx.Tx, uid string, limit float64, copies expiredCopies) (coverPick, PaidRelease, error) {
	var pick coverPick
	out := PaidRelease{Gone: copies.gone, SentAgain: copies.again}
	done, err := otherAudio(ctx, tx, uid)
	if err != nil {
		return pick, out, err
	}
	rows, err := tx.Query(ctx, coveredSQL, uid, copies.keys)
	if err != nil {
		return pick, out, err
	}
	var c span
	var key, source string
	var expired bool
	var generation int64
	picked, changed := make(map[string]float64), int64(0)
	_, err = pgx.ForEachRow(rows, []any{&key, &expired, &c.Start, &c.End, &source, &generation}, func() error {
		duration := c.End - c.Start
		switch {
		case expired && !copies.found[stagedCopy{session.IdempotencyKey(key), generation}]:
			changed++
			return nil
		case expired && c.sentAgain(done[source], picked[source]):
			out.SentAgain++
			return nil
		case out.OverLimit > 0 || out.Seconds+duration > limit:
			out.OverLimit++
			return nil
		}
		pick.keys, pick.after = append(pick.keys, key), append(pick.after, out.Seconds/PaidReleaseRate)
		out.Seconds += duration
		out.Chunks++
		if expired {
			out.Reopened++
			picked[source] = max(picked[source], c.End)
		}
		return nil
	})
	out.OverLimit += changed + copies.waiting
	return pick, out, err
}

// releaseCovered releases what the edge's signed allowance decision covers:
// chunks still held, and chunks that expired while held whose audio exists. A
// finite decision is charged to its month's receipt, once.
func (s *Store) releaseCovered(ctx context.Context, a queue.Admitting, key string, plan AudioPlan, dryRun bool) (PaidRelease, error) {
	var out PaidRelease
	if err := a.Err(); err != nil {
		return out, err
	}
	if key == "" || plan.Claim == nil {
		return out, session.ErrInvalid
	}
	uid := a.Tenant()
	copies, err := s.expiredCopies(ctx, a)
	if err != nil {
		return out, err
	}
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if out, err = s.releaseCoveredOnce(ctx, tx, uid, key, plan, copies); err != nil || !dryRun {
			return err
		}
		return errDryRun
	})
	if dryRun && errors.Is(err, errDryRun) {
		err = nil
	}
	return out, err
}

// releaseCoveredOnce answers a key that released something with its first state.
func (s *Store) releaseCoveredOnce(ctx context.Context, tx pgx.Tx, uid, key string, plan AudioPlan, copies expiredCopies) (PaidRelease, error) {
	var out PaidRelease
	// Privacy before admission, as SeedRecording does. A refusal fences pending chunks, then
	// schedules the cleanup of failed ones: a chunk reopened in between would miss both.
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid); err != nil {
		return out, err
	}
	if err := s.lockAdmission(ctx, tx, uid); err != nil {
		return out, err
	}
	digest := fmt.Sprintf("%x", sha256.Sum256([]byte(key)))
	prior := tx.QueryRow(ctx, "SELECT state FROM session_audio_reservations WHERE uid=$1 AND request_key=$2", uid, digest).Scan(&out.State)
	if !errors.Is(prior, pgx.ErrNoRows) {
		return out, prior
	}
	limit, period := CoverReleaseSeconds, ""
	if plan.metered() {
		left, err := claimLeft(ctx, tx, uid, plan)
		if err != nil {
			return out, err
		}
		limit, period = min(limit, left), plan.claimPeriod()
	}
	pick, out, err := pickCovered(ctx, tx, uid, limit, copies)
	if err != nil {
		return out, err
	}
	if out.Chunks == 0 {
		out.State = "none"
		if out.OverLimit > 0 {
			out.State = "capped"
		}
		return out, nil
	}
	out.State = "processing"
	var paidUntil int64
	if plan.paid() {
		paidUntil = plan.PaidUntil
	}
	tag, err := tx.Exec(ctx, releaseCoveredSQL, uid, pick.keys, pick.after, paidUntil, period)
	if err != nil {
		return out, err
	}
	if tag.RowsAffected() != out.Chunks {
		return out, fmt.Errorf("covered release changed %d of %d chunks", tag.RowsAffected(), out.Chunks)
	}
	if period != "" {
		if err = reserve(ctx, tx, uid, grantKey+period, period, "processing", out.Seconds); err != nil {
			return out, err
		}
	}
	return out, reserve(ctx, tx, uid, digest, plan.period(), out.State, 0)
}

// No index covers failed chunks, and the table holds millions of rows, so one call
// reads the chunks of a few owners and the caller walks on from the last one. An old
// copy is not at risk again, so it does not keep its owner on the list: a purchase
// releases it if it is held.
const coverDueSQL = `WITH o AS MATERIALIZED (SELECT DISTINCT uid FROM sessions WHERE uid>$1 ORDER BY uid LIMIT $2),
 seal AS MATERIALIZED (` + sealFrom + ` JOIN o USING(uid))
 SELECT o.uid,(SELECT extract(epoch FROM min(c.received_at))::float8 FROM session_chunks c JOIN sessions s USING(uid,session_id)
  WHERE c.uid=o.uid AND (c.state='failed' AND NOT ` + oldCopy + ` OR c.state='pending' AND c.allowance_deadline<=statement_timestamp()+interval '24 hours') AND ` + coverable + `)
 FROM o ORDER BY o.uid`

// CoverDueOwner is an owner whose held audio expires within a day, or already
// expired and is still stored. Oldest is when the first of it arrived.
type CoverDueOwner struct {
	UID    string  `json:"uid"`
	Oldest float64 `json:"oldest"`
}

// CoverDue looks at the next limit owners after one and lists those at risk. next
// is the last owner it looked at, or empty at the end. The edge decides which of
// them are covered.
func (s *Store) CoverDue(ctx context.Context, after string, limit int) (due []CoverDueOwner, next string, err error) {
	rows, err := s.pool.Query(ctx, coverDueSQL, after, limit)
	if err != nil {
		return nil, "", err
	}
	defer rows.Close()
	seen := 0
	for rows.Next() {
		var oldest *float64
		if err := rows.Scan(&next, &oldest); err != nil {
			return nil, "", err
		}
		seen++
		if oldest != nil {
			due = append(due, CoverDueOwner{UID: next, Oldest: *oldest})
		}
	}
	if seen < limit {
		next = ""
	}
	return due, next, rows.Err()
}
