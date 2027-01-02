package sessionstore

import (
	"context"
	"errors"
	"strconv"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Lease pairs a claimed chunk with its time-limited compute reservation.
type Lease struct {
	Chunk   session.Chunk
	Token   int64
	Attempt int
	Until   time.Time
}

// Reservation returns the token used to authorize or settle the lease.
func (l Lease) Reservation() string { return strconv.FormatInt(l.Token, 10) }

// DefaultMaxAttempts bounds retries when no attempt cap is configured.
const DefaultMaxAttempts = 3

// Claim selects the oldest eligible session and claims a capture-ordered
// batch from that session in one statement on the database clock.
func (s *Store) Claim(ctx context.Context, route session.Route, limit int, maxSeconds float64, lease time.Duration) ([]Lease, error) {
	return s.claim(ctx, route, limit, limit, maxSeconds, lease, DefaultMaxAttempts)
}

// ClaimGPU leases eligible GPU chunks for a compute worker.
func (s *Store) ClaimGPU(ctx context.Context, limit, backfill int, maxSeconds float64, lease time.Duration, maxAttempts int) ([]Lease, error) {
	return s.claim(ctx, session.GPU, limit, backfill, maxSeconds, lease, maxAttempts)
}

// Queue age is fixed at intake. Keep these expressions identical to the
// priority keys in migration 012, including for generic prepared plans.
const foreground = `(EXTRACT(EPOCH FROM c.received_at AT TIME ZONE 'UTC') - c.capture_end_s <= 900
        AND NOT COALESCE(c.metadata->'untrusted_capture'='true'::jsonb,false))`

const fresh = `COALESCE(c.metadata->'fresh'='true'::jsonb,false)`

const eligible = `c.route=$1 AND c.capture_end_s-c.capture_start_s <= $3
        AND c.state IN ('pending','reserved') AND c.ready_at < 'infinity'
        AND c.ready_at <= statement_timestamp() AND c.allowance_deadline IS NULL AND c.authorized_at IS NULL
        AND c.attempts < $6 AND (c.state='pending' OR c.lease_until<=statement_timestamp())`

// claimable is everything a claim requires of a seed chunk, over c (chunk), s (session) and t
// (queue_tenants): $1 route, $3 longest chunk, $6 attempt cap. The claim and the oldest-ready-age
// sample (AgeSample) share it, so a chunk nobody can claim is never reported as ready.
const claimable = `s.deleted_at IS NULL AND ` + recordEligible + ` AND ` + eligible + `
          AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)
          AND (($1<>'gpu' AND NOT ` + failedOnce + `) OR t.entitlement_check_at IS NULL OR COALESCE(c.metadata->>'funding'='byok',false))`

// The three disjoint updates use session_compute_reclaim, session_unfunded_expiry
// and session_claim_attempts. Keep the same snapshot and clock as the claim.
const expireClaims = `WITH expired_lease AS (
        UPDATE session_chunks SET state='failed',lease_until=NULL,settled_at=statement_timestamp()
        WHERE route=$1 AND state='reserved' AND authorized_at IS NULL
          AND lease_until<=statement_timestamp() AND attempts >= $6
    ), expired_allowance AS (
        UPDATE session_chunks SET state='failed',lease_until=NULL,settled_at=statement_timestamp()
        WHERE route=$1 AND state='pending' AND allowance_deadline<=statement_timestamp()
    ), exhausted AS (
        UPDATE session_chunks SET state='failed',lease_until=NULL,settled_at=statement_timestamp()
        WHERE route=$1 AND state='pending' AND allowance_deadline IS NULL AND ready_at < 'infinity' AND attempts >= $6
    ), `

// agedTurnEvery gives one seed in this many claims with backfill slots, per
// route, to a class below fresh foreground work. Aged turns rotate through
// the agedClassCount lower classes, so a steady stream in one class cannot starve another. The
// other turns keep the fresh-first order, and an empty aged turn falls back
// to it.
const agedTurnEvery = 4

// agedClassCount is the number of priority classes below fresh foreground work.
const agedClassCount = 3

// agedClassKeys returns the 1-based class's (foreground, fresh) priority
// keys, in index order.
func agedClassKeys(aged int) [2]string {
	return [agedClassCount][2]string{{"TRUE", "FALSE"}, {"FALSE", "TRUE"}, {"FALSE", "FALSE"}}[aged-1]
}

// agedClass returns the 1-based aged class for this claim, or 0.
func (s *Store) agedClass(route session.Route, backfill int) int {
	// The legacy order already mixes capture ages and is the rollback path.
	if backfill <= 0 || s.DisableAmbientIdleOnly {
		return 0
	}
	s.turnMu.Lock()
	defer s.turnMu.Unlock()
	if s.claimTurns == nil {
		s.claimTurns = make(map[session.Route]uint64)
	}
	s.claimTurns[route]++
	turn := s.claimTurns[route]
	if turn%agedTurnEvery != 0 {
		return 0
	}
	return 1 + int((turn/agedTurnEvery-1)%agedClassCount)
}

// Choose a fixed order before planning. A parameter in the sort key would
// prevent PostgreSQL from walking the index on a generic plan. An aged claim
// fixes both leading priority keys, so it walks the same index in receipt order.
func claimSQL(disableAmbientIdleOnly bool, backfill int, aged int) string {
	priority := foreground
	if disableAmbientIdleOnly {
		priority = "true"
	}
	onlyFresh := ""
	if backfill <= 0 {
		onlyFresh = " AND " + fresh + " AND " + priority + " IS TRUE"
	} else if aged > 0 {
		// Both keys must stay index conditions. The planner rewrites
		// "priority = TRUE" into the AND it wraps, so priority uses IS.
		class := agedClassKeys(aged)
		onlyFresh = " AND " + priority + " IS " + class[0] + " AND " + fresh + " = " + class[1]
	}
	// The receipt-order seed can be later than the first capture in its class.
	// Only a native recording with backfill capacity may pull earlier siblings.
	const packable = `c.uid=seed.uid AND c.session_id=seed.session_id AND ` + eligible + `
              AND (($1<>'gpu' AND NOT ` + failedOnce + `) OR NOT seed.held OR COALESCE(c.metadata->>'funding'='byok',false))`
	sameClass := fresh + `=seed.fresh AND ` + priority + `=seed.foreground`
	return expireClaims + `seed AS (
        SELECT c.uid,c.session_id,c.kind, CASE WHEN s.kind='native_record' THEN (` + openRecording + ` FOR SHARE) END AS generation,` + fresh + ` AS fresh, ` + priority + ` AS foreground,
          t.entitlement_check_at IS NOT NULL AS held
        FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
        WHERE ` + claimable + onlyFresh + `
        ORDER BY foreground DESC,fresh DESC,c.received_at,c.chunk_key LIMIT 1
        FOR UPDATE OF c SKIP LOCKED
    ), candidates AS (
        SELECT batch.uid,batch.chunk_key,batch.capture_start_s,
               batch.capture_start_s < first_in_class.capture_start_s AS predecessor
        FROM seed
        LEFT JOIN LATERAL (
            SELECT c.capture_start_s FROM session_chunks c
            WHERE seed.kind='native_record' AND $5::int>0 AND (seed.foreground OR seed.fresh)
              AND ` + packable + ` AND ` + sameClass + `
            ORDER BY c.capture_start_s,c.chunk_key LIMIT 1
            FOR UPDATE OF c SKIP LOCKED
        ) first_in_class ON true
        CROSS JOIN LATERAL (
            SELECT c.uid,c.chunk_key,c.capture_start_s FROM session_chunks c
            WHERE ` + packable + `
              AND ((` + sameClass + `) OR c.capture_start_s < first_in_class.capture_start_s)
            ORDER BY c.capture_start_s,c.chunk_key
            LIMIT CASE WHEN seed.fresh AND seed.foreground THEN $2::int ELSE LEAST($2::int,$5::int) END
            FOR UPDATE OF c SKIP LOCKED
        ) batch
    ), packed AS (
        -- If the prefix exceeds the available backfill slots, leave the fresh
        -- seed pending so it can pull the rest on the next claim.
        SELECT uid,chunk_key FROM candidates ORDER BY capture_start_s,chunk_key
        LIMIT CASE WHEN (SELECT count(*) FROM candidates WHERE predecessor) > $5::int
                   THEN $5::int ELSE $2::int END
    ), claimed AS (
		UPDATE session_chunks c SET retention_generation=(SELECT generation FROM seed),state='reserved',allowance_deadline=NULL,attempts=c.attempts+1,reservation=nextval('session_claim_token')::text,
		  reserved_at=statement_timestamp(),lease_until=statement_timestamp()+$4::bigint*interval '1 microsecond'
		FROM packed p WHERE c.uid=p.uid AND c.chunk_key=p.chunk_key
		RETURNING c.*
	)
	SELECT ` + chunkColumns + `,c.reservation::bigint,c.lease_until,c.attempts FROM claimed c ORDER BY c.capture_start_s,c.chunk_key`
}

func (s *Store) claim(ctx context.Context, route session.Route, limit, backfill int, maxSeconds float64, lease time.Duration, maxAttempts int) ([]Lease, error) {
	if aged := s.agedClass(route, backfill); aged > 0 {
		leases, err := s.claimWith(ctx, claimSQL(false, backfill, aged), route, limit, backfill, maxSeconds, lease, maxAttempts)
		if err != nil || len(leases) > 0 {
			return leases, err
		}
	}
	return s.claimWith(ctx, claimSQL(s.DisableAmbientIdleOnly, backfill, 0), route, limit, backfill, maxSeconds, lease, maxAttempts)
}

func (s *Store) claimWith(ctx context.Context, query string, route session.Route, limit, backfill int, maxSeconds float64, lease time.Duration, maxAttempts int) ([]Lease, error) {
	rows, err := s.pool.Query(ctx, query,
		route, limit, maxSeconds, lease.Microseconds(), backfill, maxAttempts)
	if err != nil {
		return nil, err
	}
	out := make([]Lease, 0, limit)
	defer rows.Close()
	for rows.Next() {
		var row Lease
		dest := append(chunkFields(&row.Chunk), &row.Token, &row.Until, &row.Attempt)
		if err := rows.Scan(dest...); err != nil {
			return nil, err
		}
		out = append(out, row)
	}
	return out, rows.Err()
}

// A grant can wait behind a writer until after the lease expires.
// Lock the matching reservation before comparing its deadline to the database clock.
const unexpiredLease = `(
    SELECT lease_until FROM session_chunks
    WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved'
    FOR NO KEY UPDATE
) > clock_timestamp()`

// Heartbeat extends a current compute lease.
func (s *Store) Heartbeat(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, lease time.Duration) (time.Time, error) {
	if err := a.Err(); err != nil {
		return time.Time{}, err
	}
	var until time.Time
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks SET lease_until=statement_timestamp()+$4::bigint*interval '1 microsecond'
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND lease_until>statement_timestamp()
		RETURNING lease_until`, a.Tenant(), key, token, lease.Microseconds()).Scan(&until)
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrLease
	}
	return until, err
}

// Holds may outlive funding eligibility, but never the lease or privacy fence.
const liveComputeReservation = `c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved'
		  AND c.lease_until>statement_timestamp()
		  AND s.uid=c.uid AND s.session_id=c.session_id AND s.deleted_at IS NULL
		  AND NOT EXISTS (SELECT FROM session_owner_privacy p WHERE p.uid=c.uid AND p.refused)`

// Admission and dispatch must check the same lease and current policy. A chunk
// that failed on the GPU or at its first vendor also waits out a deletion that is
// queued but not yet applied, so its audio never leaves again after the owner deleted it.
const activeComputeReservation = liveComputeReservation + `
          AND (s.kind<>'native_record' OR c.retention_generation=(` + openRecording + ` FOR SHARE))
          AND ((c.route<>'gpu' AND NOT ` + failedOnce + `) OR COALESCE(c.metadata->>'funding'='byok',false) OR EXISTS (SELECT FROM queue_tenants t WHERE t.uid=$1 AND t.entitlement_check_at IS NULL))
          AND (NOT ` + failedOnce + ` OR (` + visibleSession + `))`

const authorizeSQL = `UPDATE session_chunks c SET authorized_at=clock_timestamp()
		FROM sessions s WHERE c.authorized_at IS NULL AND ` + unexpiredLease + ` AND ` + activeComputeReservation + `
 AND (NOT ` + finalTry + ` OR ($4 AND EXISTS (SELECT FROM queue_tenants t WHERE t.uid=$1
 AND NOT ` + keepNoAudio + ` AND ` + recoveryFences + ` AND ` + addsNothingNew + `)))`

// Authorize is a one-shot grant. A repeated call, including a retry after an
// ambiguous response, cannot return another grant.
func (s *Store) Authorize(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var extra bool
	err := s.pool.QueryRow(ctx, authorizeSQL+" AND s.journal_generation IS NULL RETURNING "+finalTry, a.Tenant(), key, token, s.SecondError).Scan(&extra)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err == nil && extra {
		s.finalOutcome("granted", 1)
	}
	return err == nil, err
}

const recheckGPUSQL = `SELECT s.journal_generation FROM session_chunks c, sessions s
        WHERE c.route IN ('gpu','cohere') AND c.authorized_at IS NOT NULL AND ` + activeComputeReservation

// RecheckGPU validates a previously granted reservation without granting,
// renewing or settling it. Unpaid reservations cannot dispatch.
func (s *Store) RecheckGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	var generation *int64
	err := s.pool.QueryRow(ctx, recheckGPUSQL, a.Tenant(), key, token).Scan(&generation)
	if errors.Is(err, pgx.ErrNoRows) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	return generation == nil, nil
}

// Release can only reopen a reservation that never crossed the paid boundary.
func (s *Store) Release(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration) (bool, error) {
	return s.release(ctx, a, key, token, after, 0)
}

// Undeliver reopens a reservation that never reached a worker and gives its attempt back.
func (s *Store) Undeliver(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration) (bool, error) {
	return s.release(ctx, a, key, token, after, 1)
}

func (s *Store) release(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration, refund int) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET
		state=CASE WHEN s.deleted_at IS NOT NULL THEN 'failed' ELSE 'pending' END,
		reservation=NULL,reserved_at=NULL,lease_until=NULL,attempts=c.attempts-$5::int,
		settled_at=CASE WHEN s.deleted_at IS NOT NULL THEN statement_timestamp() ELSE c.settled_at END,
		ready_at=statement_timestamp()+$4::bigint*interval '1 microsecond'
		FROM sessions s
		WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved' AND c.authorized_at IS NULL
		  AND s.uid=c.uid AND s.session_id=c.session_id`,
		a.Tenant(), key, token, after.Microseconds(), refund)
	return tag.RowsAffected() == 1, err
}

// DeferAuthorizedGPU parks a held dispatch without charging the attempt.
// Only GPU work has no external vendor call to reconcile after a grant.
func (s *Store) DeferAuthorizedGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration) (bool, error) {
	return s.DeferMeasuredGPU(ctx, a, key, token, after, false)
}

// DeferMeasuredGPU returns the attempt. The defer endpoint supplies no
// measurement, so the next answer cannot be treated as a first observation.
func (s *Store) DeferMeasuredGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration, heard bool) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET
        metadata=CASE WHEN c.kind='native_record' AND c.object_generation>0
          THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object(
            CASE WHEN $5 THEN 'gpu_heard_generation' ELSE 'gpu_deferred_generation' END,c.object_generation)
          ELSE c.metadata END, state='pending',reservation=NULL,reserved_at=NULL,
		lease_until=NULL,authorized_at=NULL,attempts=c.attempts-1,
		ready_at=statement_timestamp()+$4::bigint*interval '1 microsecond'
		FROM sessions s WHERE c.route='gpu' AND c.authorized_at IS NOT NULL AND `+liveComputeReservation,
		a.Tenant(), key, token, after.Microseconds(), heard)
	return tag.RowsAffected() == 1, err
}

// Keep threshold evidence separate from the terminal outcome. Neither is
// a transcription, and both are valid only on the same object generation.
const rememberSpeech = `CASE WHEN $5::float8>0 AND c.kind='native_record' AND c.object_generation>0
          THEN COALESCE(c.metadata,'{}'::jsonb)||jsonb_build_object('gpu_heard_generation',c.object_generation)
            ||CASE WHEN $5::float8>=2 AND $5::float8<=c.capture_end_s-c.capture_start_s+0.0000625
                THEN jsonb_build_object('gpu_two_seconds_generation',c.object_generation) ELSE '{}'::jsonb END
          ELSE c.metadata END`

// FailGPU records a definitive failed GPU report. ExpireAuthorized retries a
// grant whose worker never reported.
func (s *Store) FailGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, maxAttempts int, terminal bool) (session.State, error) {
	return s.FailMeasuredGPU(ctx, a, key, token, maxAttempts, terminal, nil)
}

// FailMeasuredGPU retains a positive observation on the failed attempt's
// own copy. A missing observation is never evidence of silence.
func (s *Store) FailMeasuredGPU(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, maxAttempts int, terminal bool, heard *float64) (session.State, error) {
	if err := a.Err(); err != nil {
		return "", err
	}
	var state session.State
	var seconds float64
	err := s.pool.QueryRow(ctx, `UPDATE session_chunks c SET
        metadata=`+rememberSpeech+`,
        state=CASE WHEN $6 OR attempts >= $4 THEN 'failed' ELSE 'pending' END,
        reservation=NULL,reserved_at=NULL,lease_until=NULL,authorized_at=NULL,
        ready_at=statement_timestamp()+`+gpuBackoff+`
        FROM sessions s
        WHERE c.route='gpu' AND `+liveComputeReservation+`
        RETURNING c.state,c.capture_end_s-c.capture_start_s`, a.Tenant(), key, token, maxAttempts, heard, terminal).Scan(&state, &seconds)
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrLease
	}
	if err == nil && state == session.Failed {
		s.observeAudio(AudioEvent{Kind: "failed", Seconds: seconds})
	}
	return state, err
}

// SettlementState separates a successful prior commit from a stale token before
// adapters read an object that a prior completion may already have deleted.
func (s *Store) SettlementState(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, transcript bool) (settled bool, err error) {
	if scopeErr := a.Err(); scopeErr != nil {
		return false, scopeErr
	}
	err = s.pool.QueryRow(ctx, `SELECT settled_at IS NOT NULL FROM session_chunks
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND authorized_at IS NOT NULL
		  AND (settled_at IS NULL OR (`+matchingSettlement+`))`,
		a.Tenant(), key, token, session.Complete, transcript).Scan(&settled)
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrLease
	}
	return settled, err
}
