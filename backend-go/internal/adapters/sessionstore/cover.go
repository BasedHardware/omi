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
// for the next call.
const CoverReleaseSeconds = 8 * 3600.0

// The bucket keeps staged audio 14 days during incident #29267 and 7 days
// otherwise. A chunk whose object is already gone fails again without a send.
const keptAudio = `(c.object_uri IS NOT NULL AND c.staging_purge_at IS NULL AND
 CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0)
 ELSE c.received_at END > statement_timestamp()-interval '13 days 20 hours')`

// overdueHold is due to fail but no claim has expired it yet.
const overdueHold = `(c.state='pending' AND c.allowance_deadline<=statement_timestamp() AND NOT ` + byokChunk + `)`

// expiredHold is a chunk that only ran out its hold: it was never sent.
const expiredHold = `(c.state='failed' AND c.allowance_deadline IS NOT NULL AND c.settled_at>=c.allowance_deadline
 AND c.authorized_at IS NULL AND c.result IS NULL AND c.kind='external_upload' AND NOT ` + byokChunk + `)`

// stillReopenable keeps an expired chunk closed after a privacy change, under a
// recording retention hold, on journal and backfill lanes, which have their own
// handback, and once a handback to Python could have finished. A sealed epoch
// is still Go's while one of its chunks is unsettled.
const stillReopenable = `(s.journal_generation IS NULL
 AND NOT COALESCE(c.metadata ?| ARRAY['journal_content','hold_content'],false)
 AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid
 AND p.generation<>COALESCE((c.metadata->>'privacy_generation')::bigint,0))
 AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
 AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND NOT EXISTS (SELECT FROM session_engine_seals e WHERE e.uid=c.uid
 AND e.sealed_through>=COALESCE((c.metadata->>'engine_epoch')::bigint,1)
 AND NOT EXISTS (SELECT FROM session_chunks o WHERE o.uid=e.uid AND o.state IN ('pending','reserved')
 AND COALESCE((o.metadata->>'engine_epoch')::bigint,1)<=e.sealed_through)))`

// $2 is the seconds this call may release and $3 the pace. Oldest first, so a
// finite allowance pays for the audio closest to deletion. cover_release follows
// the audio to its conversation, whose summary is then not announced as new.
const releaseCoveredSQL = `WITH candidates AS (
 SELECT c.chunk_key,c.capture_start_s,c.state,c.capture_end_s-c.capture_start_s AS duration,
 CASE WHEN c.state='pending' THEN CASE WHEN t.entitlement_check_at IS NULL THEN 'ready' ELSE 'blocked' END
 WHEN NOT ` + keptAudio + ` THEN 'no_audio'
 WHEN t.entitlement_check_at IS NULL AND ` + stillReopenable + ` THEN 'ready' ELSE 'blocked' END AS verdict
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND (` + heldChunk + ` OR ` + overdueHold + ` OR ` + expiredHold + `) AND ` + visibleSession + `
 ), ranked AS (
 SELECT chunk_key,state,duration,sum(duration) OVER (ORDER BY capture_start_s,chunk_key) AS through
 FROM candidates WHERE verdict='ready'
 ), released AS (
 UPDATE session_chunks c SET state='pending',settled_at=NULL,allowance_deadline=NULL,attempts=0,
 ready_at=statement_timestamp()+(r.through-r.duration)/$3::float8*interval '1 second',
 metadata=COALESCE(c.metadata,'{}'::jsonb)||'{"cover_release": true}'::jsonb
 ||CASE WHEN $4::bigint>0 THEN jsonb_build_object('paid_until',$4::bigint) ELSE '{}'::jsonb END
 FROM ranked r WHERE c.uid=$1 AND c.chunk_key=r.chunk_key AND r.through<=$2 AND c.state=r.state
 RETURNING c.session_id,r.state,r.duration
 ), sessions_reopened AS (
 UPDATE sessions s SET last_chunk_at=clock_timestamp(),empty_at=NULL,
 initialize_started_at=CASE WHEN s.empty_at IS NULL THEN s.initialize_started_at END
 FROM (SELECT DISTINCT session_id FROM released WHERE state='failed') r WHERE s.uid=$1 AND s.session_id=r.session_id
 ) SELECT (SELECT count(*) FROM released WHERE state='pending'),(SELECT count(*) FROM released WHERE state='failed'),
 (SELECT count(*) FROM ranked WHERE through>$2),
 (SELECT count(*) FROM candidates WHERE verdict='no_audio'),(SELECT count(*) FROM candidates WHERE verdict='blocked'),
 (SELECT COALESCE(sum(duration),0) FROM released)`

// releaseCovered releases what the edge's signed allowance decision covers:
// chunks still held, and chunks that expired while held whose audio exists. A
// finite decision is charged to the month's receipt, once.
func (s *Store) releaseCovered(ctx context.Context, a queue.Admitting, key string, plan AudioPlan, dryRun bool) (PaidRelease, error) {
	var out PaidRelease
	if err := a.Err(); err != nil {
		return out, err
	}
	if key == "" || plan.Claim == nil {
		return out, session.ErrInvalid
	}
	uid := a.Tenant()
	digest := fmt.Sprintf("%x", sha256.Sum256([]byte(key)))
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		prior := tx.QueryRow(ctx, "SELECT state FROM session_audio_reservations WHERE uid=$1 AND request_key=$2", uid, digest).Scan(&out.State)
		if !errors.Is(prior, pgx.ErrNoRows) {
			return prior
		}
		limit := CoverReleaseSeconds
		if plan.metered() {
			left, err := claimLeft(ctx, tx, uid, plan)
			if err != nil {
				return err
			}
			limit = min(limit, left)
		}
		var paidUntil int64
		if plan.paid() {
			paidUntil = plan.PaidUntil
		}
		if err := tx.QueryRow(ctx, releaseCoveredSQL, uid, limit, PaidReleaseRate, paidUntil).
			Scan(&out.Held, &out.Reopened, &out.OverLimit, &out.NoAudio, &out.Blocked, &out.Seconds); err != nil {
			return err
		}
		out.Chunks = out.Held + out.Reopened
		switch {
		case out.Chunks > 0:
			out.State = "processing"
		case out.OverLimit > 0:
			out.State = "capped"
		default:
			out.State = "none"
		}
		if plan.metered() && out.Seconds > 0 {
			if err := reserve(ctx, tx, uid, grantKey+plan.period(), plan.period(), "processing", out.Seconds); err != nil {
				return err
			}
		}
		if err := reserve(ctx, tx, uid, digest, plan.period(), out.State, 0); err != nil || !dryRun {
			return err
		}
		return errDryRun
	})
	if dryRun && errors.Is(err, errDryRun) {
		err = nil
	}
	return out, err
}

// CoverCandidate is an owner whose held audio is due soon or already expired.
type CoverCandidate struct {
	UID     string  `json:"uid"`
	Held    int64   `json:"held"`
	Expired int64   `json:"expired"`
	Seconds float64 `json:"seconds"`
}

// No index covers failed chunks, so this reads the chunk table once per page.
const coverCandidatesSQL = `SELECT c.uid,count(*) FILTER (WHERE c.state='pending'),count(*) FILTER (WHERE c.state='failed'),
 sum(c.capture_end_s-c.capture_start_s)
 FROM session_chunks c JOIN sessions s USING(uid,session_id)
 WHERE c.uid>$1 AND ((c.state='pending' AND c.allowance_deadline<=statement_timestamp()+interval '24 hours' AND NOT ` + byokChunk + `)
 OR (` + expiredHold + ` AND ` + keptAudio + ` AND ` + stillReopenable + `)) AND ` + visibleSession + `
 GROUP BY c.uid ORDER BY c.uid LIMIT $2`

// CoverCandidates pages owners whose allowance the edge must check again before
// their held audio expires, or while their expired audio still exists.
func (s *Store) CoverCandidates(ctx context.Context, after string, limit int) ([]CoverCandidate, error) {
	rows, err := s.pool.Query(ctx, coverCandidatesSQL, after, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[CoverCandidate])
}
