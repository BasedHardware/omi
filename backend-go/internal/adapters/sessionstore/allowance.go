package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A parked chunk has no wake time. Its only audio copy is staged under the
// session-staging prefix, which the bucket lifecycle deletes at object age 7
// days, so parking stamps a deadline 6 days after the earlier of admission and
// staging; an expired chunk fails and is no longer offered as processable. A
// reused staged object can predate admission: a GCS generation is the object's
// creation time in microseconds, so it bounds the staging age.
const parkedChunk = "(c.ready_at='infinity' OR c.allowance_deadline IS NOT NULL)"
const parkDeadline = `LEAST(statement_timestamp()+interval '6 days',
 CASE WHEN c.object_generation>1000000000000000 THEN to_timestamp(c.object_generation/1000000.0)+interval '6 days' END)`
const heldChunk = `c.state='pending' AND NOT ` + byokChunk + ` AND
 (c.allowance_deadline IS NULL OR c.allowance_deadline>statement_timestamp()) AND
 (` + parkedChunk + ` OR ((c.route='gpu' OR COALESCE(c.metadata ? 'gpu_handover',false)) AND t.entitlement_check_at IS NOT NULL))`

const visibleSession = `s.deleted_at IS NULL AND NOT EXISTS (
 SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)
 AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid
 AND (p.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,''))
 OR (p.conversation_id='' AND p.finished_at IS NULL)))`

const heldAudioSQL = `WITH recordings AS (
 SELECT c.session_id, min(c.capture_start_s) AS started,
 sum(c.capture_end_s-c.capture_start_s) AS duration
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND ` + heldChunk + ` AND ` + visibleSession + `
 GROUP BY c.session_id)
 SELECT session_id,floor(started)::bigint,ceil(duration)::bigint,
 count(*) OVER(),ceil(sum(duration) OVER())::bigint FROM recordings
 ORDER BY started DESC,session_id LIMIT 20`

// HeldAudio returns the complete owner totals and a bounded recording page in
// one snapshot. Multiple uploads referencing the same chunk never double count.
func (s *Store) HeldAudio(ctx context.Context, a queue.Admitting) (userstail.HeldAudio, error) {
	var out userstail.HeldAudio
	if err := a.Err(); err != nil {
		return out, err
	}
	rows, err := s.pool.Query(ctx, heldAudioSQL, a.Tenant())
	if err != nil {
		return out, err
	}
	defer rows.Close()
	for rows.Next() {
		var r userstail.HeldRecording
		if err := rows.Scan(&r.ID, &r.StartedAt, &r.Seconds, &out.Count, &out.Seconds); err != nil {
			return out, err
		}
		out.Recordings = append(out.Recordings, r)
	}
	return out, rows.Err()
}

// AudioPlan is a server-side observation. It is never decoded from upload metadata.
type AudioPlan struct {
	Plan      string
	PaidUntil int64
	NewFree   bool
	Now       time.Time
	// Grant is the edge's bound on this month's free seconds. See bindGrant.
	Grant int64
}

func (p AudioPlan) period() string { return p.Now.UTC().Format("2006-01") }
func (p AudioPlan) paid() bool     { return p.PaidUntil > p.Now.Unix() }

// Reserve duration once under the same tenant lock as admission. A billing
// period changes the budget for a new choice, never the eligibility of a row.
func available(ctx context.Context, tx database, uid string, plan AudioPlan, automatic bool) (float64, error) {
	if plan.paid() {
		return 0, nil
	}
	if automatic && !plan.NewFree {
		return 0, nil
	}
	var reserved float64
	err := tx.QueryRow(ctx, `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid=$1 AND ($2 OR period=$3) AND request_key NOT LIKE $4`, uid, automatic, plan.period(), grantCapKey+"%").Scan(&reserved)
	return max(0, userstail.FreeSeconds-reserved), err
}

// The monthly free grant keeps two receipts in the reservation table, so no
// schema changes: the audio it admitted this month, and the ceiling the first
// grant of the month set. The ceiling is not audio, and no sum counts it.
const (
	grantKey    = "monthly:"
	grantCapKey = "monthly-cap:"
)

// bindGrant attaches the edge's grant to an unpaid Basic observation of the
// grant's own month. Anything else keeps the plan as observed: a paid plan,
// the introductory grant and another month's grant are never widened by it.
func bindGrant(plan *AudioPlan, g *session.FreeGrant) {
	if plan == nil || g == nil || plan.paid() || plan.NewFree || plan.Plan != rules.Basic ||
		g.Seconds <= 0 || g.Period != plan.period() {
		return
	}
	plan.Grant = min(g.Seconds, userstail.FreeSeconds)
}

// grantLeft is what the monthly grant still admits, under the tenant lock.
// Concurrent uploads each carry an allowance read taken before the others'
// audio was processed, so the first read of the month fixes a ceiling and every
// admission is charged to it: together they never exceed it, and a later,
// lower read (usage landed) only shrinks it. The ceiling is what the edge saw
// remaining before this engine took any of it, so audio this engine already
// transcribed and the edge already counts is charged once, not twice.
func grantLeft(ctx context.Context, tx pgx.Tx, uid string, plan AudioPlan) (float64, error) {
	period := plan.period()
	if _, err := tx.Exec(ctx, "INSERT INTO owner_usage(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
		return 0, err
	}
	var ceiling, spent float64
	if err := tx.QueryRow(ctx, `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ($1,$2,$3,'none',$4) ON CONFLICT(uid,request_key) DO UPDATE SET seconds=session_audio_reservations.seconds
 RETURNING seconds`, uid, grantCapKey+period, period, plan.Grant).Scan(&ceiling); err != nil {
		return 0, err
	}
	err := tx.QueryRow(ctx, `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid=$1 AND request_key=$2`, uid, grantKey+period).Scan(&spent)
	return max(0, min(float64(plan.Grant), ceiling-spent)), err
}

// The tenant lock protects the balance check and receipt in the same transaction.
func reserve(ctx context.Context, tx pgx.Tx, uid, request, period, state string, seconds float64) error {
	if _, err := tx.Exec(ctx, "INSERT INTO owner_usage(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ($1,$2,$3,$4,$5) ON CONFLICT(uid,request_key) DO UPDATE
 SET seconds=session_audio_reservations.seconds+excluded.seconds`, uid, request, period, state, seconds)
	return err
}

const parkSQL = `WITH inputs AS (
 SELECT c.chunk_key,c.route='gpu' AND t.entitlement_check_at IS NOT NULL AS blocked,
 sum(c.capture_end_s-c.capture_start_s) OVER(ORDER BY c.capture_start_s,c.chunk_key) AS seconds
 FROM session_chunks c JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND c.chunk_key=ANY($2) AND NOT ` + byokChunk + `
 ), decisions AS (
 SELECT chunk_key,blocked OR ($3 AND $4::bigint=0 AND seconds>$5) AS held FROM inputs
 ), stamped AS (
 UPDATE session_chunks c SET ready_at=CASE WHEN d.held THEN 'infinity' ELSE c.ready_at END,
 allowance_deadline=CASE WHEN d.held THEN ` + parkDeadline + ` ELSE c.allowance_deadline END,
 metadata=CASE WHEN $4>0 THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('paid_until',$4)
 ELSE c.metadata END
 FROM decisions d WHERE c.uid=$1 AND c.chunk_key=d.chunk_key
 RETURNING CASE WHEN NOT d.held THEN c.capture_end_s-c.capture_start_s ELSE 0 END AS duration)
 SELECT COALESCE(sum(duration),0) FROM stamped`

// stampAdmission only sees newly inserted rows. A replay cannot re-arm a grant.
func stampAdmission(ctx context.Context, tx pgx.Tx, uid string, keys []string, plan *AudioPlan) error {
	if len(keys) == 0 {
		return nil
	}
	var remaining float64
	var paidUntil int64
	if plan != nil {
		var err error
		if plan.Grant > 0 && !plan.paid() && !plan.NewFree {
			remaining, err = grantLeft(ctx, tx, uid, *plan)
		} else {
			remaining, err = available(ctx, tx, uid, *plan, true)
		}
		if err != nil {
			return err
		}
		if plan.paid() {
			paidUntil = plan.PaidUntil
		}
	}
	var seconds float64
	err := tx.QueryRow(ctx, parkSQL, uid, keys, plan != nil, paidUntil, remaining).Scan(&seconds)
	if err != nil {
		return err
	}
	if plan != nil && !plan.paid() && seconds > 0 {
		key := "intro:"
		if plan.Grant > 0 && !plan.NewFree {
			key = grantKey
		}
		return reserve(ctx, tx, uid, key+plan.period(), plan.period(), "processing", seconds)
	}
	return nil
}

// releaseHeldSQL paces released rows oldest first when $5>0: each becomes
// claimable once the audio parked before it has had $5 seconds per second.
const releaseHeldSQL = `WITH held AS (
 SELECT c.chunk_key,t.entitlement_check_at IS NULL AS funded,
 sum(c.capture_end_s-c.capture_start_s) OVER (ORDER BY c.capture_start_s DESC,c.chunk_key) AS seconds,
 sum(c.capture_end_s-c.capture_start_s) OVER (ORDER BY c.capture_start_s,c.chunk_key)-(c.capture_end_s-c.capture_start_s) AS earlier
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND ` + heldChunk + ` AND ` + visibleSession + `
 ), chosen AS (
 UPDATE session_chunks c SET ready_at=statement_timestamp()+CASE WHEN $5::float8>0 THEN h.earlier/$5::float8 ELSE 0 END*interval '1 second',
 allowance_deadline=NULL,
 metadata=CASE WHEN $2::boolean THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('paid_until',$4::bigint) ELSE c.metadata END
 FROM held h WHERE c.uid=$1 AND c.chunk_key=h.chunk_key AND h.funded
 AND ($2 OR h.seconds<=$3) AND c.state='pending' RETURNING c.capture_end_s-c.capture_start_s AS duration)
 SELECT EXISTS(SELECT FROM held),COALESCE(sum(duration),0),count(*) FROM chosen`

// ProcessHeld only releases the authenticated owner's currently funded rows.
// Never clear a tenant-wide entitlement or grant permission for future uploads.
func (s *Store) ProcessHeld(ctx context.Context, a queue.Admitting, key string, plan AudioPlan) (userstail.Backlog, error) {
	out, _, err := s.processHeld(ctx, a, key, plan, releaseMode{})
	return out, err
}

// releaseMode tunes processHeld for ReleasePaid. The zero value is ProcessHeld's.
type releaseMode struct {
	// Rate paces released rows oldest first, Rate seconds of audio per
	// wall-clock second; zero makes every released row claimable now.
	Rate float64
	// DryRun runs the same statement and rolls it back, reporting what a
	// release would do without writing a row or a receipt.
	DryRun bool
}

// errDryRun rolls back a dry run's transaction.
var errDryRun = errors.New("dry run")

// released is what one ProcessHeld statement unparked.
type released struct {
	Chunks  int64
	Seconds float64
}

// processHeld is ProcessHeld with a release mode.
func (s *Store) processHeld(ctx context.Context, a queue.Admitting, key string, plan AudioPlan, mode releaseMode) (userstail.Backlog, released, error) {
	var out userstail.Backlog
	var done released
	if err := a.Err(); err != nil {
		return out, done, err
	}
	if key == "" || plan.Now.IsZero() || mode.Rate < 0 {
		return out, done, session.ErrInvalid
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
		remaining, err := available(ctx, tx, uid, plan, false)
		if err != nil {
			return err
		}
		var waiting bool
		var seconds float64
		err = tx.QueryRow(ctx, releaseHeldSQL,
			uid, plan.paid(), remaining, plan.PaidUntil, mode.Rate).Scan(&waiting, &seconds, &done.Chunks)
		if err != nil {
			return err
		}
		done.Seconds = seconds
		switch {
		case seconds > 0:
			out.State = "processing"
		case waiting:
			out.State = "capped"
		default:
			out.State = "none"
		}
		if plan.paid() {
			seconds = 0
		}
		if err := reserve(ctx, tx, uid, digest, plan.period(), out.State, seconds); err != nil || !mode.DryRun {
			return err
		}
		return errDryRun
	})
	// The rolled-back transaction committed nothing; a failed rollback leaves an
	// uncommitted transaction that Postgres discards with the connection.
	if mode.DryRun && errors.Is(err, errDryRun) {
		err = nil
	}
	out.Exhausted = out.State == "capped"
	return out, done, err
}
