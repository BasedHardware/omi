package sessionstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"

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
// creation time in microseconds, so it bounds the staging age. A copy under a hold
// is not deleted by age and does not count (reopenExpiredSQL).
const parkedChunk = "(c.ready_at='infinity' OR c.allowance_deadline IS NOT NULL)"
const parkDeadline = `LEAST(statement_timestamp()+interval '6 days',
 CASE WHEN c.object_generation>1000000000000000 AND NOT COALESCE(c.metadata ? 'held_copy',false) THEN to_timestamp(c.object_generation/1000000.0)+interval '6 days' END)`
const heldChunk = `c.state='pending' AND NOT ` + byokChunk + ` AND
 (c.allowance_deadline IS NULL OR c.allowance_deadline>statement_timestamp()) AND
 (` + parkedChunk + ` OR ((c.route='gpu' OR COALESCE(c.metadata ? 'gpu_handover',false) OR COALESCE(c.metadata ? 'vendor_resend',false)) AND t.entitlement_check_at IS NOT NULL))`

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
	// Claim is the edge's allowance decision for this upload. See bindClaim.
	Claim *session.AllowanceClaim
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
 WHERE uid=$1 AND ($2 OR period=$3) AND request_key !~ $4`, uid, automatic, plan.period(), receiptKeys).Scan(&reserved)
	return max(0, userstail.FreeSeconds-reserved), err
}

// The monthly claim keeps one receipt in the reservation table, so no schema
// changes: the audio it admitted this month.
const grantKey = "monthly:"

// speechKey receipts hold the platform speech seconds this engine settled for
// ordinary sync uploads in a month (not the audio Python already debits: journals,
// cap holds and Records). They are what the usage publisher reads, and no
// reservation sum counts them.
const (
	speechKey  = "speech:"
	freshKey   = "fresh:"
	meteredKey = "metered:"
	// receiptKeys matches the receipt rows, which no reservation sum counts.
	receiptKeys = "^(speech|fresh|metered|claim|claimat):"
	// usageKeys are the receipts that hold speech seconds. The stored decision
	// (claim, claimat) holds an allowance and a clock time and is never speech.
	usageKeys = "^(speech|fresh|metered):"
	// claimKey and claimAtKey keep the owner's latest signed decision for a month:
	// the seconds it allowed and when it was signed. Not a reservation.
	claimKey   = "claim:"
	claimAtKey = "claimat:"
	// claimTTL is how long the latest decision stands in for the edge. Python's own
	// use since it is unknown, so past this nothing is released on its word.
	claimTTL = 15 * time.Minute
	// fundedSeconds stands for "no limit" in a stored claim.
	fundedSeconds = 1e12
)

// A claim, never an upload or a receipt replay, starts a compute attempt.
// False records an allowance refusal across release and re-admission.
// A row predating the migration has no reliable admission history.
const recoveryDecision = `CASE WHEN c.service_recovery IS FALSE THEN false
 WHEN c.compute_started THEN true ELSE c.service_recovery END`

func waiveRepeat(enabled, ordinary, repeat, exhausted bool) bool {
	return enabled && ordinary && repeat && !exhausted
}

// settleReservedSQL gives back what a settled chunk reserved above what it used:
// Waived completions already returned their own reservation in settle. It runs once
// per chunk under the tenant lock, whichever path settled it.
const settleReservedSQL = `WITH done AS (
 SELECT chunk_key, (metadata->>'free_reserved')::float8 AS reserved,
  CASE WHEN state='complete' THEN LEAST((metadata->>'free_reserved')::float8, speech_seconds) ELSE 0 END AS kept
 FROM session_chunks WHERE uid=$1 AND metadata->>'free_period'=$2 AND state IN ('complete','failed')
 AND NOT COALESCE(metadata ? 'free_settled',false) FOR UPDATE
 ), marked AS (
 UPDATE session_chunks c SET metadata=c.metadata||'{"free_settled":true}'::jsonb
 FROM done d WHERE c.uid=$1 AND c.chunk_key=d.chunk_key RETURNING d.reserved-d.kept AS refund)
 UPDATE session_audio_reservations SET seconds=GREATEST(0,seconds-(SELECT COALESCE(sum(refund),0) FROM marked))
 WHERE uid=$1 AND request_key=$3 AND EXISTS (SELECT FROM marked)`

// retakeSQL finds what a failed chunk gave back, and lets settling correct it again.
const retakeSQL = `UPDATE session_chunks SET metadata=metadata-'free_settled'
 WHERE uid=$1 AND chunk_key=$2 AND metadata ? 'free_settled' AND metadata ? 'free_reserved'
 RETURNING metadata->>'free_period',(metadata->>'free_reserved')::float8`

// retake reserves a failed chunk's seconds again when it gets another try, under the tenant lock.
// Without them other audio takes its place, and its speech is published but never taken off.
func retake(ctx context.Context, tx pgx.Tx, uid, key string) error {
	var period string
	var seconds float64
	err := tx.QueryRow(ctx, retakeSQL, uid, key).Scan(&period, &seconds)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil
	}
	if err != nil {
		return err
	}
	return reserve(ctx, tx, uid, grantKey+period, period, "processing", seconds)
}

// bindClaim attaches the edge's decision. "Funded" holds in any month: it has
// no amount to charge. A seconds claim is for the month the edge read, which is
// this month or, for a proof that crossed midnight UTC at month end, the last.
// Its seconds, zero included, are charged to that month's receipt. A claim of
// any other month leaves the plan as observed.
func bindClaim(plan *AudioPlan, c *session.AllowanceClaim) {
	if plan == nil || c == nil || (!c.Funded && (c.Seconds < 0 || (c.Period != plan.period() && c.Period != plan.previousPeriod()))) {
		return
	}
	plan.Claim = c
}

// previousPeriod is the month before the observation's.
func (p AudioPlan) previousPeriod() string {
	now := p.Now.UTC()
	return time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC).AddDate(0, -1, 0).Format("2006-01")
}

// claimPeriod is the month a metered claim is charged to.
func (p AudioPlan) claimPeriod() string {
	if p.metered() {
		return p.Claim.Period
	}
	return p.period()
}

// funded is true when the edge allowed the owner without limit.
func (p AudioPlan) funded() bool { return p.Claim != nil && p.Claim.Funded }

// metered is true when the edge allowed only some seconds.
func (p AudioPlan) metered() bool { return p.Claim != nil && !p.Claim.Funded }

// claimLeft is what a metered claim still admits, under the tenant lock. The
// edge's remainder counts only usage Firestore holds, which has the seconds this
// engine settled and published under the claim and nothing else of Go's, so
// the edge adds those back and every second reserved this month is taken off
// here: admitted under the claim, released by the Process choice, or granted
// by the introductory allowance. Concurrent uploads each carry the same
// remainder and are charged one after another against it.
func claimLeft(ctx context.Context, tx pgx.Tx, uid string, plan AudioPlan) (float64, error) {
	var spent float64
	period := plan.claimPeriod()
	if _, err := tx.Exec(ctx, settleReservedSQL, uid, period, grantKey+period); err != nil {
		return 0, err
	}
	err := tx.QueryRow(ctx, `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid=$1 AND period=$2 AND request_key !~ $3`, uid, period, receiptKeys).Scan(&spent)
	return max(0, float64(plan.Claim.Seconds)-spent), err
}

// recordClaim keeps the decision an admission was made under, under the tenant lock.
func recordClaim(ctx context.Context, tx pgx.Tx, uid string, plan AudioPlan) error {
	period, seconds := plan.claimPeriod(), fundedSeconds
	if plan.metered() {
		seconds = float64(plan.Claim.Seconds)
	}
	if _, err := tx.Exec(ctx, "INSERT INTO owner_usage(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ($1,$2,$4,'none',$5),($1,$3,$4,'none',$6)
 ON CONFLICT(uid,request_key) DO UPDATE SET seconds=excluded.seconds`,
		uid, claimKey+period, claimAtKey+period, period, seconds, float64(plan.Now.Unix()))
	return err
}

// ownerLeft is what the owner may still have processed in a month, for every
// caller that has no upload in hand (the Process choice, the release of held audio
// and the subscription view): the latest signed decision, minus everything Go has reserved in it
// since Python resolved it. Seconds Go settled and published are in the signed
// number and in the reservations alike, so they come off once. Unknown when no
// decision is current: Python's own use since then cannot be seen, so the caller
// must not release or report from Go's reservations alone.
func ownerLeft(ctx context.Context, tx database, uid, period string, now time.Time) (left float64, known bool, err error) {
	var allowed, at, spent float64
	err = tx.QueryRow(ctx, `SELECT
 COALESCE(max(seconds) FILTER (WHERE request_key=$2),-1),
 COALESCE(max(seconds) FILTER (WHERE request_key=$3),0),
 COALESCE(sum(seconds) FILTER (WHERE request_key !~ $4),0)
 FROM session_audio_reservations WHERE uid=$1 AND period=$5`,
		uid, claimKey+period, claimAtKey+period, receiptKeys, period).Scan(&allowed, &at, &spent)
	if err != nil || allowed < 0 || at < float64(now.Add(-claimTTL).Unix()) {
		return 0, false, err
	}
	return max(0, allowed-spent), true, nil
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
 intro_receipt=CASE WHEN NOT d.held AND $6::text='' THEN NULLIF($7::text,'') END,
 allowance_waited=d.held OR c.allowance_waited IS TRUE,
 service_recovery=CASE WHEN d.held THEN false ELSE c.service_recovery END,
 allowance_deadline=CASE WHEN d.held THEN ` + parkDeadline + ` ELSE c.allowance_deadline END,
 metadata=CASE WHEN $4>0 THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('paid_until',$4)
 WHEN $6::text<>'' AND NOT d.held THEN COALESCE(c.metadata,'{}'::jsonb)||
 jsonb_build_object('free_period',$6::text,'free_reserved',c.capture_end_s-c.capture_start_s)
 ELSE c.metadata END
 FROM decisions d WHERE c.uid=$1 AND c.chunk_key=d.chunk_key
 RETURNING CASE WHEN NOT d.held THEN c.capture_end_s-c.capture_start_s ELSE 0 END AS duration)
 SELECT COALESCE(sum(duration),0) FROM stamped`

// admissionTerms is what an upload's plan and decision allow it.
type admissionTerms struct {
	remaining float64 // seconds left, for a plan or decision that has a number
	capped    bool    // hold what is past remaining
	paidUntil int64
	receipt   string // the reservation key charged; empty charges nothing
	period    string // the month a metered decision is charged to; empty otherwise
}

// termsFor reads what is left for the plan, and keeps the decision it carries.
// A funded claim on a recording speaks for that recording alone: the seconds left
// stay with the owner's last upload.
func termsFor(ctx context.Context, tx pgx.Tx, uid string, kind session.Kind, plan AudioPlan) (admissionTerms, error) {
	var err error
	if plan.funded() {
		terms := admissionTerms{}
		if plan.paid() {
			terms.paidUntil = plan.PaidUntil
		}
		if kind != session.ExternalUpload {
			return terms, nil
		}
		return terms, recordClaim(ctx, tx, uid, plan)
	}
	if plan.metered() {
		terms := admissionTerms{receipt: grantKey + plan.claimPeriod(), period: plan.claimPeriod()}
		if terms.remaining, err = claimLeft(ctx, tx, uid, plan); err != nil {
			return terms, err
		}
		// Python admits a whole upload when anything is left and charges what it
		// transcribes, so a clip that crosses the limit is admitted with the
		// rest of its upload, and nothing is admitted once nothing is left.
		terms.capped = terms.remaining <= 0
		return terms, recordClaim(ctx, tx, uid, plan)
	}
	terms := admissionTerms{capped: true}
	if plan.paid() {
		terms.paidUntil = plan.PaidUntil
	} else {
		terms.receipt = "intro:" + plan.period()
	}
	terms.remaining, err = available(ctx, tx, uid, plan, true)
	return terms, err
}

// stampAdmission only sees new rows and reopened holds. A replay cannot re-arm a grant.
func (s *Store) stampAdmission(ctx context.Context, tx pgx.Tx, uid string, kind session.Kind, keys []string, plan *AudioPlan) error {
	if len(keys) == 0 {
		return nil
	}
	var terms admissionTerms
	if plan != nil {
		var err error
		if terms, err = termsFor(ctx, tx, uid, kind, *plan); err != nil {
			return err
		}
	}
	var seconds float64
	// Always reserve the ordinary grant. Only an enrolled admission gets
	// a per-clip receipt that can later adjust the aggregate reservation.
	var introReceipt string
	if s.WaiveServiceRecovery && terms.period == "" {
		introReceipt = terms.receipt
	}
	err := tx.QueryRow(ctx, parkSQL, uid, keys, terms.capped, terms.paidUntil, terms.remaining, terms.period, introReceipt).Scan(&seconds)
	if err != nil {
		return err
	}
	if seconds > 0 && terms.receipt != "" {
		return reserve(ctx, tx, uid, terms.receipt, plan.claimPeriod(), "processing", seconds)
	}
	return nil
}

// releaseHeldSQL paces released rows oldest first when $5>0: each becomes
// claimable once the audio parked before it has had $5 seconds per second. $6 is
// the month a finite release is charged to: its rows are tagged as an admission
// under the claim is, so settling corrects them and the edge adds them back once.
// $7 names the only chunks to release and spends a finite allowance on the oldest
// first. Null releases any, newest first.
const releaseHeldSQL = `WITH held AS (
 SELECT c.chunk_key,t.entitlement_check_at IS NULL AS funded,
 sum(c.capture_end_s-c.capture_start_s) OVER (ORDER BY c.capture_start_s DESC,c.chunk_key) AS seconds,
 sum(c.capture_end_s-c.capture_start_s) OVER (ORDER BY c.capture_start_s,c.chunk_key)-(c.capture_end_s-c.capture_start_s) AS earlier
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND ` + heldChunk + ` AND ` + visibleSession + `
 AND ($7::text[] IS NULL OR c.chunk_key=ANY($7))
 ), chosen AS (
 UPDATE session_chunks c SET ready_at=statement_timestamp()+CASE WHEN $5::float8>0 THEN h.earlier/$5::float8 ELSE 0 END*interval '1 second',
 allowance_deadline=NULL,service_recovery=COALESCE(c.service_recovery,false),
 metadata=(COALESCE(c.metadata,'{}'::jsonb)-'fresh')||
 CASE WHEN $2::boolean THEN jsonb_build_object('paid_until',$4::bigint)
 ELSE jsonb_build_object('free_period',$6::text,'free_reserved',c.capture_end_s-c.capture_start_s) END
 FROM held h WHERE c.uid=$1 AND c.chunk_key=h.chunk_key AND h.funded
 AND ($2 OR CASE WHEN $7 IS NOT NULL THEN h.earlier+c.capture_end_s-c.capture_start_s ELSE h.seconds END<=$3) AND c.state='pending' RETURNING c.capture_end_s-c.capture_start_s AS duration)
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

// releasable is what the owner's held audio may use. A paid owner has no number,
// and it is unknown when no current decision says.
func releasable(ctx context.Context, tx database, uid string, plan AudioPlan) (left float64, known bool, err error) {
	switch {
	case plan.NewFree:
		return ownerLeftIntro(ctx, tx, uid, plan)
	case plan.paid():
		return 0, true, nil
	default:
		return ownerLeft(ctx, tx, uid, plan.period(), plan.Now)
	}
}

// releaseChosen unparks what the plan covers and records the answer for a replay.
func releaseChosen(ctx context.Context, tx pgx.Tx, uid, digest string, plan AudioPlan, remaining, rate float64) (state string, done released, err error) {
	var waiting bool
	err = tx.QueryRow(ctx, releaseHeldSQL,
		uid, plan.paid(), remaining, plan.PaidUntil, rate, plan.period(), nil).Scan(&waiting, &done.Seconds, &done.Chunks)
	if err != nil {
		return "", done, err
	}
	switch {
	case done.Seconds > 0:
		state = "processing"
	case waiting:
		state = "capped"
	default:
		state = "none"
	}
	// The request row only answers a replay; the seconds go to the month's
	// receipt, where settling can give back what they did not use.
	if !plan.paid() && done.Seconds > 0 {
		if err := reserve(ctx, tx, uid, grantKey+plan.period(), plan.period(), "processing", done.Seconds); err != nil {
			return state, done, err
		}
	}
	return state, done, reserve(ctx, tx, uid, digest, plan.period(), state, 0)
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
		remaining, known, err := releasable(ctx, tx, uid, plan)
		if err != nil {
			return err
		}
		if !known {
			// No current decision: keep the audio held, record nothing, so a retry
			// with the same key is judged afresh once the edge has spoken.
			out.State = "waiting_choice"
			return nil
		}
		if out.State, done, err = releaseChosen(ctx, tx, uid, digest, plan, remaining, mode.Rate); err != nil || !mode.DryRun {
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

// ownerLeftIntro is the introductory allowance's own balance, for an owner the
// account grants it explicitly (`NewFree`). It is Go's number by design.
func ownerLeftIntro(ctx context.Context, tx database, uid string, plan AudioPlan) (float64, bool, error) {
	left, err := available(ctx, tx, uid, plan, false)
	return left, true, err
}
