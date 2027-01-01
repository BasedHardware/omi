package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"slices"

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

const copyWritten = `CASE WHEN c.object_generation>1000000000000000
  THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END`

// copyKept holds while the bucket's age rule isn't about to delete the chunk's stored copy.
const copyKept = copyWritten + `>statement_timestamp()-
  CASE WHEN statement_timestamp()<'2027-01-11 14:00:00+00'::timestamptz THEN interval '13 days 20 hours' ELSE interval '6 days 20 hours' END`

// copyMayBeLocked holds while a lock may still keep a chunk's stored copy past copyKept.
// The row does not know, so only expiredCopies decides. Without the bounds in $2 and $3
// each release would look up every copy that went by its age. It ends a day before the locks do.
const copyMayBeLocked = `(` + copyWritten + `>=$2 AND ` + copyWritten + `<$3 AND ` + copyWritten + `>statement_timestamp()-interval '59 days')`

// The expired fence keeps an expired chunk closed when its stored copy is about to be
// deleted by age, when an owner privacy purge began after its upload, or once a
// handback to Python could have finished. A sealed epoch is still Go's while one
// of its chunks is unsettled. The bucket deletes a copy by its own age, and a GCS
// generation is the time the copy was written: earlier than admission when a copy
// is reused, later when a new upload replaced it. The bucket's 14-day rule returns
// to 7 days on January 11 at 18:00 UTC (deploy/workerd/README.md). copyKept returns four
// hours earlier, so nothing reopened is still waiting when the copies go.
const expiredCopy = `(c.kind='external_upload' AND ` + copyKept + ` AND ` + samePrivacy + `)`

// coverCopy is expiredCopy for a covered release, which can also take a locked copy.
const coverCopy = `(c.kind='external_upload' AND (` + copyKept + ` OR ` + copyMayBeLocked + `) AND ` + samePrivacy + `)`

const samePrivacy = `NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
  AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))`

const drainedSeal = `NOT EXISTS (SELECT FROM session_chunks u WHERE u.uid=e.uid AND u.state IN ('pending','reserved')
 AND COALESCE((u.metadata->>'engine_epoch')::bigint,1)<=e.sealed_through)`

const chunkEpoch = `COALESCE((c.metadata->>'engine_epoch')::bigint,1)`
const notHandedBack = `NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid
 AND e.sealed_through>=` + chunkEpoch + ` AND ` + drainedSeal + `)`
const expiredFence = `(` + expiredCopy + ` AND ` + notHandedBack + `)`

const coverAccess = `NOT ` + byokChunk + ` AND ` + visibleSession + ` AND NOT ` + retained

const retained = `EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
  AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))`

const pendingCover = `(c.state='pending' AND ` + parkedChunk + `)`
const ownerCoverable = ` FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND t.entitlement_check_at IS NULL AND ` + coverAccess + `
 AND (` + pendingCover + ` OR (` + expiredHold + ` AND ` + coverCopy + ` AND ` + notHandedBack + `))`

// onlyLocked is true for an expired chunk whose copy is there only while it is locked. That keeps it lockedFor
// longer than its age does: until then every other copy goes sooner, so it can wait.
const onlyLocked = `(c.state='failed' AND NOT ` + copyKept + `)`
const lockedFor = `interval '52 days'`
const canWait = `(` + onlyLocked + ` AND ` + copyWritten + `>statement_timestamp()-` + lockedFor + `)`

const oldestFirst = ` ORDER BY c.capture_start_s,c.chunk_key`

// Oldest first, so a finite allowance pays for the audio closest to deletion. That is why
// locked audio, which can wait for the next month's allowance, comes last.
const waitersLast = ` ORDER BY ` + canWait + `,c.capture_start_s,c.chunk_key`

const expiredSQL = `SELECT c.chunk_key,c.object_uri,c.object_generation,` + onlyLocked + ownerCoverable + ` AND c.state='failed'` + waitersLast

const coveredSQL = `SELECT c.chunk_key,c.state='failed',` + canWait + `,c.capture_start_s,c.capture_end_s,COALESCE(c.object_generation,0),
 COALESCE(NULLIF(c.metadata->>'source',''),'omi'),COALESCE(c.metadata->>'client_device_id',''),
 ` + dated +
	ownerCoverable + waitersLast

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
 metadata=(COALESCE(c.metadata,'{}'::jsonb)-'fresh'-'free_settled'-'free_reserved'-'free_period')
  ||CASE WHEN $4::bigint>0 THEN jsonb_build_object('paid_until',$4::bigint) ELSE '{}'::jsonb END
  ||CASE WHEN $5::text<>'' THEN jsonb_build_object('free_period',$5::text,'free_reserved',c.capture_end_s-c.capture_start_s) ELSE '{}'::jsonb END
 FROM picked p WHERE c.uid=$1 AND c.chunk_key=p.chunk_key AND c.state IN ('pending','failed')`

// stagedCopy names one stored copy of a chunk's audio.
type stagedCopy struct {
	key        session.IdempotencyKey
	generation int64
}

type checkedCopies map[stagedCopy]session.StagedCopy

func (copies checkedCopies) available(c coveredChunk) bool {
	status := copies[stagedCopy{c.key, c.generation}]
	return !c.expired || status == session.CopyStored || status == session.CopyHeld
}

// expiredCopies looks up the stored copies of the owner's expired chunks, oldest
// first, and maps each one it looked up to whether it exists. A row can name a
// copy that is gone: a new upload replaced it and was then refused, or the bucket
// deleted it early. A copy that needs its lock and has none is about to go too. The
// calls run before the release takes any lock. It stops after the first batch that
// found a copy, so missing ones never hide the rest.
func (s *Store) expiredCopies(ctx context.Context, a queue.Admitting) (checkedCopies, error) {
	rows, err := s.pool.Query(ctx, expiredSQL, a.Tenant(), s.locked.From, s.locked.Until)
	if err != nil {
		return nil, err
	}
	needsLock := make(map[session.IdempotencyKey]bool)
	chunks, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (c session.Chunk, err error) {
		var needs bool
		err = row.Scan(&c.Key, &c.Object.URI, &c.Object.Generation, &needs)
		needsLock[c.Key] = needs
		return c, err
	})
	if err != nil {
		return nil, err
	}
	copies := make(checkedCopies)
	for batch := range slices.Chunk(chunks, copyChecks) {
		stored, err := s.Copies.Stored(ctx, a, batch)
		if err != nil {
			return nil, err
		}
		found := false
		for i, c := range batch {
			status := stored[i]
			if status == session.CopyStored && needsLock[c.Key] {
				status = session.NoCopy
			}
			copies[stagedCopy{c.Key, c.Object.Generation}] = status
			found = found || status == session.CopyStored || status == session.CopyHeld
		}
		if found {
			break
		}
	}
	return copies, nil
}

// coverPick is what one release returns to work, oldest first, each with its delay.
type coverPick struct {
	keys  []string
	after []float64
	// aside are chunks to set aside, each with how many of its seconds are already recorded.
	aside    []string
	recorded []float64
}

// pickCovered locks what the owner's cover may release and picks up to limit
// seconds of it. The rest is only counted. An expired chunk is picked only while
// its row names a copy that copies found. One not looked up, there or in recorded,
// waits for the next call.
func (s *Store) pickCovered(ctx context.Context, tx pgx.Tx, uid string, limit float64, copies checkedCopies, recorded map[session.IdempotencyKey]float64, look *recordingLook) (coverPick, PaidRelease, error) {
	var pick coverPick
	var out PaidRelease
	rows, err := tx.Query(ctx, coveredSQL+` FOR UPDATE OF c`, uid, s.locked.From, s.locked.Until)
	if err != nil {
		return pick, out, err
	}
	chunks, err := pgx.CollectRows(rows, scanCovered)
	var deferred int64
	for _, c := range chunks {
		stored, checked := copies[stagedCopy{c.key, c.generation}]
		seconds, read := recorded[c.key]
		switch {
		case c.expired && stored == session.CopyBarred:
			out.Barred++
		case c.expired && checked && stored == session.NoCopy:
			out.Gone++
		case seconds > 0:
			pick.aside, pick.recorded = append(pick.aside, string(c.key)), append(pick.recorded, seconds)
			out.Recorded++
			out.RecordedSeconds += seconds
			out.LeftSeconds += c.seconds() - seconds
		case !read && c.dated && overlaps(c.at, look.unknown[c.by]):
			// Count this hold without ending the allowance available to later chunks.
			deferred++
		case out.OverLimit > 0 || c.expired && !checked || !read || out.Seconds+c.seconds() > limit:
			out.OverLimit++
		default:
			pick.keys, pick.after = append(pick.keys, string(c.key)), append(pick.after, out.Seconds/PaidReleaseRate)
			out.Seconds += c.seconds()
			out.Chunks++
			if c.expired {
				out.Reopened++
			}
		}
	}
	out.OverLimit += deferred
	return pick, out, err
}

// releaseCovered releases what the edge's signed allowance decision covers:
// chunks still held, and chunks that expired while held whose audio exists, unless
// the owner's conversations already have that audio. A finite decision is charged to
// its month's receipt, once.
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
	look := &recordingLook{limit: recordedReads}
	recorded, err := s.recordedSeconds(ctx, a, copies, look)
	if err != nil {
		return out, err
	}
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if out, err = s.releaseCoveredOnce(ctx, tx, uid, key, plan, copies, recorded, look); err != nil || !dryRun {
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
func (s *Store) releaseCoveredOnce(ctx context.Context, tx pgx.Tx, uid, key string, plan AudioPlan, copies checkedCopies, recorded map[session.IdempotencyKey]float64, look *recordingLook) (PaidRelease, error) {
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
	pick, out, err := s.pickCovered(ctx, tx, uid, limit, copies, recorded, look)
	if err != nil {
		return out, err
	}
	if out.Recorded > 0 {
		if _, err = tx.Exec(ctx, setAsideSQL, uid, pick.aside, pick.recorded); err != nil {
			return out, err
		}
	}
	if out.Chunks == 0 {
		out.State = "none"
		if out.OverLimit > 0 || out.Barred > 0 {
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

// dueSince orders the owners of a review by whose audio goes first.
const dueSince = `c.received_at+CASE WHEN ` + onlyLocked + ` THEN ` + lockedFor + ` ELSE interval '0' END`

// Keep the cursor over all owners, including empty pages. Scan each partial
// index once within the page bounds, then check drained seals once per expired
// owner and probe privacy and retention by their full keys.
const coverDueSQL = `WITH page AS MATERIALIZED (SELECT DISTINCT uid FROM sessions WHERE uid>$1 ORDER BY uid LIMIT $4),
 risk AS MATERIALIZED (
  SELECT c.uid,c.session_id,c.received_at AS since,NULL::bigint AS epoch FROM session_chunks c
  WHERE c.uid>$1 AND c.uid<=(SELECT max(uid) FROM page) AND NOT ` + byokChunk + `
   AND ` + pendingCover + ` AND c.allowance_deadline<=statement_timestamp()+interval '24 hours'
  UNION ALL
  SELECT c.uid,c.session_id,` + dueSince + `,` + chunkEpoch + ` FROM session_chunks c
  WHERE c.uid>$1 AND c.uid<=(SELECT max(uid) FROM page) AND NOT ` + byokChunk + `
   AND ` + expiredHold + ` AND ` + coverCopy + `),
 drained AS MATERIALIZED (SELECT owners.uid,(SELECT e.sealed_through FROM session_engine_seals e
  WHERE e.uid=owners.uid AND ` + drainedSeal + `) AS sealed_through
  FROM (SELECT DISTINCT uid FROM risk WHERE epoch IS NOT NULL) owners),
 due AS (SELECT c.uid,min(c.since) AS oldest FROM risk c JOIN sessions s USING(uid,session_id)
  LEFT JOIN drained d ON d.uid=c.uid
  WHERE (c.epoch IS NULL OR d.sealed_through IS NULL OR c.epoch>d.sealed_through) AND ` + accessibleSession + `
  AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id='' AND p.finished_at IS NULL)
  AND NOT EXISTS (SELECT FROM unnest(ARRAY[s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')]) AS k(id)
   WHERE (SELECT true FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id=k.id)
      OR (SELECT true FROM session_record_retention r WHERE r.uid=c.uid AND r.conversation_id=k.id AND r.blocked))
  GROUP BY c.uid)
 SELECT page.uid,extract(epoch FROM due.oldest)::float8 FROM page LEFT JOIN due USING(uid) ORDER BY page.uid`

// CoverDueOwner is an owner whose held audio expires within a day, or already
// expired and is still stored. Oldest is when the first of it arrived, later by as much as a lock keeps it longer.
type CoverDueOwner struct {
	UID    string  `json:"uid"`
	Oldest float64 `json:"oldest"`
}

// CoverDue looks at the next limit owners after one and lists those at risk. next
// is the last owner it looked at, or empty at the end. The edge decides which of
// them are covered.
func (s *Store) CoverDue(ctx context.Context, after string, limit int) (due []CoverDueOwner, next string, err error) {
	rows, err := s.pool.Query(ctx, coverDueSQL, after, s.locked.From, s.locked.Until, limit)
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
