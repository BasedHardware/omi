package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// CoverReleaseSeconds bounds the audio one covered release makes claimable, so
// that one owner's backlog cannot crowd out new recordings. The rest stays held
// or stored for the next call.
const CoverReleaseSeconds = 8 * 3600.0

// copyKept holds while the bucket's age rule isn't about to delete the chunk's stored copy.
const copyKept = `CASE WHEN c.object_generation>1000000000000000
  THEN to_timestamp(c.object_generation/1000000.0) ELSE c.received_at END>statement_timestamp()-
  CASE WHEN statement_timestamp()<'2027-01-11 14:00:00+00'::timestamptz THEN interval '13 days 20 hours' ELSE interval '6 days 20 hours' END`

// erasedTime says a deleted recording's time meets an expired chunk's. The deletion
// removed that recording's rows, so nothing else shows that the chunk may be another
// cut of it. A new upload of that time is refused the same way (pg.SessionCaptureBlocked,
// within session.CaptureGap).
const erasedTime = `EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id<>''
 AND (p.fenced_at IS NULL AND (p.capture_start_s IS NULL OR p.capture_end_s IS NULL)
  OR p.capture_start_s<=c.capture_end_s+120 AND p.capture_end_s>=c.capture_start_s-120))`

// erasedSince says a recording that Go did not make was deleted after a chunk was recorded, and the
// chunk may be its file. Its deletion stores no time, or that of the files Go joined to it. Only a
// recording Go made, named as session.SessionID and SuccessorID do, has its whole time (erasedTime).
// That goes for an iPhone's too: once the recording's row is gone, there is nothing left to compare
// the chunk with. The fence of a single deleted chunk is no recording.
const erasedSince = `EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id<>''
 AND p.conversation_id NOT LIKE 'chunk/%' AND (p.capture_start_s IS NULL OR p.conversation_id NOT LIKE 'bss\_%')
 AND p.enqueued_at>=to_timestamp(c.capture_start_s))`

// sealFrom is one owner's sealed epochs, and whether Go still has work of them. It
// is read once for a query: the same for every chunk, it walks the owner's chunks.
// Audio that a release brought back into a finished epoch does not make it unfinished.
const sealFrom = `SELECT e.uid,e.sealed_through,EXISTS (SELECT FROM session_chunks o WHERE o.uid=e.uid AND o.state IN ('pending','reserved')
  AND NOT COALESCE(o.metadata ? 'epoch_over',false)
  AND COALESCE((o.metadata->>'engine_epoch')::bigint,1)<=e.sealed_through) AS open FROM session_engine_seals e`

// sameOwnerPrivacy is a phone upload with no owner privacy purge begun since.
const sameOwnerPrivacy = `(c.kind='external_upload' AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
  AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0)))`

// expiredFence keeps an expired chunk closed when an owner privacy purge began after
// its upload, or once a handback to Python could have finished. A sealed epoch is
// still Go's while one of its chunks is unsettled, and when Go itself took every
// epoch since: a handback gives the next one to Python (batch_engine_pin.py). It
// reads the query's own seal (sealFrom).
//
// Older audio, of a finished epoch or with an old copy, needs a call that asks for it ($3)
// and proof that nobody else had it.
const expiredFence = `(` + sameOwnerPrivacy + ` AND NOT ` + erasedTime + ` AND (NOT ` + olderAudio + ` OR $3::bool AND NOT ` + unproven + `))`

// unproven says that older audio may be somewhere else already: its time is a guess, a recording
// was deleted that could be it, or an epoch since has no receipt of Go's, whatever else its own
// epoch has left to do.
const unproven = `(` + guessedTime + ` OR ` + erasedSince + `
 OR EXISTS (SELECT FROM seal e,generate_series(COALESCE((c.metadata->>'engine_epoch')::bigint,1)+1,e.sealed_through+1) AS later(epoch)
  WHERE e.uid=c.uid AND NOT EXISTS (SELECT FROM session_external_receipts r WHERE r.uid=e.uid AND r.committed AND r.epoch=later.epoch)))`

const olderAudio = `(` + oldCopy + ` OR EXISTS (SELECT FROM seal e WHERE e.uid=c.uid AND NOT e.open
 AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1)))`

// coverable is a held or expired chunk a covered owner may have transcribed. A
// deleted, refused or retained recording is never one.
const coverable = `((c.state='pending' AND ` + parkedChunk + `) OR (` + expiredHold + ` AND ` + expiredFence + `)) AND ` + openable

const openable = `NOT ` + byokChunk + ` AND ` + visibleSession + ` AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
  AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))`

const ownerChunks = ` FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND t.entitlement_check_at IS NULL AND `

const ownerCoverable = ownerChunks + coverable

// Oldest first, so a finite allowance pays for the audio closest to deletion.
const oldestFirst = ` ORDER BY c.capture_start_s,c.chunk_key`

const ownerSeal = `seal AS MATERIALIZED (` + sealFrom + ` WHERE e.uid=$1)`

// chunkSource is what recorded a chunk, as a conversation's source is read.
const chunkSource = `COALESCE(NULLIF(c.metadata->>'source',''),'omi')`

// coveredSQL lists the held chunks, and those of the expired ones in $2. already_recorded
// is zero on one an operator gave back.
const coveredSQL = `WITH ` + ownerSeal + `
 SELECT c.chunk_key,c.state='failed',c.capture_start_s,c.capture_end_s,COALESCE(c.object_generation,0),
 ` + chunkSource + `,COALESCE(c.metadata->>'client_device_id',''),
 c.kind='external_upload' AND ` + oneIPhone + ` AND NOT COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false)
 AND NOT COALESCE(c.metadata ?| ARRAY['already_recorded','journal_generation','journal_content','hold_content'],false),` + givenBack + `,c.state='failed' AND ` + olderAudio +
	ownerCoverable + ` AND (c.state='pending' OR c.chunk_key=ANY($2))` + oldestFirst

// releaseCoveredSQL returns the picked chunks to work at their paced start. A
// reopened chunk's session may have closed as empty when the hold ran out. A
// finite release is tagged as an admission under the claim is, so settling gives
// back what a chunk did not use, also when an earlier release of it was settled.
// Days of held speech are not today's, so they stop counting as fresh: fair use
// would judge an owner who has just paid by them.
// epoch_over marks a chunk reopened after its sealed epoch had no work left (sealFrom).
const releaseCoveredSQL = `WITH ` + ownerSeal + `, picked AS (
 SELECT c.chunk_key,c.session_id,c.state='failed' AS expired,r.after,
 c.state='failed' AND EXISTS (SELECT FROM seal e WHERE NOT e.open AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1)) AS over
 FROM unnest($2::text[],$3::float8[]) AS r(chunk_key,after) JOIN session_chunks c ON c.uid=$1 AND c.chunk_key=r.chunk_key
 ), reopened AS (
 UPDATE sessions SET last_chunk_at=clock_timestamp(),` + reopenEmptySQL + `
 WHERE uid=$1 AND session_id IN (SELECT session_id FROM picked WHERE expired))
 UPDATE session_chunks c SET state='pending',settled_at=NULL,allowance_deadline=NULL,
 ready_at=statement_timestamp()+p.after*interval '1 second',
 metadata=(COALESCE(c.metadata,'{}'::jsonb)-'fresh'-CASE WHEN $5::text<>'' THEN 'free_settled' ELSE '' END)
  ||CASE WHEN p.over THEN '{"epoch_over":true}'::jsonb ELSE '{}'::jsonb END
  ||CASE WHEN $4::bigint>0 THEN jsonb_build_object('paid_until',$4::bigint) ELSE '{}'::jsonb END
  ||CASE WHEN $5::text<>'' THEN jsonb_build_object('free_period',$5::text,'free_reserved',c.capture_end_s-c.capture_start_s) ELSE '{}'::jsonb END
 FROM picked p WHERE c.uid=$1 AND c.chunk_key=p.chunk_key AND c.state IN ('pending','failed')`

// coverPick is what one release returns to work, oldest first, each with its delay.
type coverPick struct {
	keys  []string
	after []float64
	// aside are chunks to set aside, each with how many of its seconds are already recorded.
	aside    []string
	recorded []float64
}

// pickCovered locks what the owner's cover may release and picks up to limit
// seconds of it, oldest first. The rest is only counted. An expired chunk is picked
// only while its row names the copy that was found, and once: one that the owner's
// other audio covers stays closed. A chunk that recorded does not have waits for the
// next call.
func pickCovered(ctx context.Context, tx pgx.Tx, uid string, limit float64, copies expiredCopies, recorded map[session.IdempotencyKey]float64) (coverPick, PaidRelease, error) {
	var pick coverPick
	out := PaidRelease{Gone: int64(len(copies.gone)), NotConsidered: copies.unread}
	done, err := otherAudio(ctx, tx, uid)
	if err != nil {
		return pick, out, err
	}
	rows, err := tx.Query(ctx, coveredSQL+` FOR UPDATE OF c`, uid, copies.keys, copies.older)
	if err != nil {
		return pick, out, err
	}
	chunks, err := pgx.CollectRows(rows, scanCovered)
	picked, changed := make(map[capture]float64), int64(0)
	for _, c := range chunks {
		seconds, read := recorded[c.key]
		switch {
		case c.expired && !copies.found[stagedCopy{c.key, c.generation}]:
			changed++
		case seconds == inUnsealed:
			out.Unsealed++
		case seconds > 0:
			pick.aside, pick.recorded = append(pick.aside, string(c.key)), append(pick.recorded, seconds)
			out.Recorded++
			out.RecordedSeconds += seconds
			out.LeftSeconds += c.seconds() - seconds
		case read && c.expired && !c.givenBack && c.at.sentAgain(done.of(c.by), pickedUntil(picked, c.by)):
			out.SentAgain++
		case out.OverLimit > 0 || !read || out.Seconds+c.seconds() > limit:
			out.OverLimit++
		default:
			pick.keys, pick.after = append(pick.keys, string(c.key)), append(pick.after, out.Seconds/PaidReleaseRate)
			out.Seconds += c.seconds()
			out.Chunks++
			if c.expired {
				out.Reopened++
				picked[c.by] = max(picked[c.by], c.at.end)
			}
		}
	}
	out.OverLimit += changed + copies.waiting
	if len(chunks) > 0 {
		out.OverLimit += int64(len(copies.again)) // compared once nothing else is left
	} else {
		out.SentAgain += int64(len(copies.again))
	}
	return pick, out, err
}

// releaseCovered releases what the edge's signed allowance decision covers:
// chunks still held, and chunks that expired while held whose audio exists, unless
// the owner's conversations already have that audio. older adds the expired audio that
// expiredFence keeps for a call that asks. A finite decision is charged to its month's
// receipt, once.
func (s *Store) releaseCovered(ctx context.Context, a queue.Admitting, key string, plan AudioPlan, older, dryRun bool) (PaidRelease, error) {
	var out PaidRelease
	if err := a.Err(); err != nil {
		return out, err
	}
	if key == "" || plan.Claim == nil {
		return out, session.ErrInvalid
	}
	uid := a.Tenant()
	copies, err := s.expiredCopies(ctx, a, older)
	if err != nil {
		return out, err
	}
	recorded, err := s.recordedSeconds(ctx, a, copies.keys)
	if err == nil && len(recorded) == 0 && len(copies.again) > 0 {
		recorded, err = s.recordedAgain(ctx, a, &copies)
	}
	if err != nil {
		return out, err
	}
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if out, err = s.releaseCoveredOnce(ctx, tx, uid, key, plan, copies, recorded); err != nil || !dryRun {
			return err
		}
		return errDryRun
	})
	if dryRun && errors.Is(err, errDryRun) {
		err = nil
		if older {
			err = s.pool.QueryRow(ctx, unprovenSQL, uid).Scan(&out.Unproven, &out.AfterDeletion)
		}
	}
	return out, err
}

// releaseCoveredOnce answers a key that released something with its first state.
func (s *Store) releaseCoveredOnce(ctx context.Context, tx pgx.Tx, uid, key string, plan AudioPlan, copies expiredCopies, recorded map[session.IdempotencyKey]float64) (PaidRelease, error) {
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
	pick, out, err := pickCovered(ctx, tx, uid, limit, copies, recorded)
	if err != nil {
		return out, err
	}
	if out.Recorded > 0 {
		if _, err = tx.Exec(ctx, setAsideSQL, uid, pick.aside, pick.recorded); err != nil {
			return out, err
		}
	}
	if err = copies.markGone(ctx, tx, uid); err != nil {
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
	rows, err := s.pool.Query(ctx, coverDueSQL, after, limit, false)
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
