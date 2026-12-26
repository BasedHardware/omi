package sessionstore

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A metadata lookup never runs under a row lock. Only the exact owner, key and
// generation checked here may be released. The adapter validates the object path.
type waitingCopies map[string]int64

const waitingPrivacy = visibleSession + `
 AND NOT COALESCE((c.metadata->>'copy_pauses')::int>=3,false)
 AND c.staging_purge_at IS NULL AND c.staging_purge_if_refused_at IS NULL
 AND NOT EXISTS (SELECT FROM session_record_retention r WHERE r.uid=c.uid AND r.blocked
 AND r.conversation_id IN (s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')))
 AND NOT EXISTS (SELECT FROM session_privacy_purges d WHERE d.uid=c.uid AND d.conversation_id<>''
 AND COALESCE(s.target_conversation_id,'')='' AND
 ((d.fenced_at IS NULL AND (d.capture_start_s IS NULL OR d.capture_end_s IS NULL))
 OR (d.capture_start_s<=c.capture_end_s+120 AND d.capture_end_s>=c.capture_start_s-120)))`

const waitingSQL = `SELECT c.chunk_key,c.object_uri,c.object_generation,c.capture_start_s,c.capture_end_s
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=$1
 WHERE c.uid=$1 AND ((c.state='pending' AND ` + parkedChunk + `) OR ($3 AND ` + expiredHold + `)) AND NOT ` + byokChunk + `
 AND ($3 OR c.allowance_deadline IS NULL OR c.allowance_deadline>statement_timestamp())
 AND t.entitlement_check_at IS NULL AND c.object_uri IS NOT NULL AND ` + waitingPrivacy + `
 AND ($2::text[] IS NULL OR c.chunk_key=ANY($2))` + oldestFirst

func (s *Store) checkWaiting(ctx context.Context, a queue.Admitting, wanted []string, expired bool, budget float64) (waitingCopies, error) {
	rows, err := s.pool.Query(ctx, waitingSQL, a.Tenant(), wanted, expired)
	if err != nil {
		return nil, err
	}
	chunks, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (c session.Chunk, err error) {
		return c, row.Scan(&c.Key, &c.Object.URI, &c.Object.Generation, &c.CaptureStart, &c.CaptureEnd)
	})
	if err != nil {
		return nil, err
	}
	allowed := make(waitingCopies, len(chunks))
	// A settlement may free only a few seconds. Stop at the first batch
	// that can use them instead of scanning the backlog after each file.
	for len(chunks) > 0 && budget > 0 {
		n := 0
		for sum := 0.0; n < min(128, len(chunks)) && sum < budget; n++ {
			sum += chunks[n].CaptureEnd - chunks[n].CaptureStart
		}
		copies, err := s.checkedCopies(ctx, a, chunks[:n])
		if err != nil {
			return nil, err
		}
		for i, c := range chunks[:n] {
			if copies[i] {
				allowed[string(c.Key)] = c.Object.Generation
				budget -= c.CaptureEnd - c.CaptureStart
			}
		}
		chunks = chunks[n:]
	}
	return allowed, nil
}

var errPolicyUnavailable = errors.New("session: audio policy unavailable")

func (s *Store) checkedCopies(ctx context.Context, a queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	if s.Policy == nil {
		return nil, errPolicyUnavailable
	}
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	copies, err := s.Policy.Processable(ctx, a, chunks)
	if err != nil {
		return nil, err
	}
	if len(copies) != len(chunks) || ctx.Err() != nil {
		return nil, errPolicyUnavailable
	}
	return copies, nil
}

// Return any reserved minutes before waiting for another allowance decision.
// Unmetered audio can retry directly. Stop after three refusals in either case.
// Keep the object reference and bound the wait by the original staging age.
func (s *Store) pauseCopy(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token, stage string) error {
	ctx, cancel := pg.Cleanup(ctx, 3*time.Second)
	defer cancel()
	uid := a.Tenant()
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `WITH held AS (
 SELECT c.chunk_key,c.metadata->>'free_period' AS period,(c.metadata->>'free_reserved')::float8 AS seconds,
 c.metadata->>'free_reserved' IS NULL AND COALESCE((c.metadata->>'copy_pauses')::int,0)<2 AS retry
 FROM session_chunks c WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved'
 AND c.lease_until>statement_timestamp() AND c.result IS NULL AND `+stage+` FOR UPDATE
 ), parked AS (
 UPDATE session_chunks c SET state='pending',lease_until=NULL,reservation=NULL,reserved_at=NULL,authorized_at=NULL,
 ready_at=CASE WHEN h.retry THEN statement_timestamp()+interval '2 minutes' ELSE 'infinity' END,
 allowance_deadline=CASE WHEN NOT h.retry THEN LEAST(c.received_at+interval '6 days',`+parkDeadline+`) END,
 attempts=GREATEST(0,c.attempts-1),
 metadata=(COALESCE(c.metadata,'{}'::jsonb)-'free_period'-'free_reserved'-'free_settled')
 || jsonb_build_object('copy_pauses',COALESCE((c.metadata->>'copy_pauses')::int,0)+1)
 FROM held h WHERE c.uid=$1 AND c.chunk_key=h.chunk_key RETURNING h.period,h.seconds)
 UPDATE session_audio_reservations r SET seconds=GREATEST(0,r.seconds-p.seconds) FROM parked p
 WHERE r.uid=$1 AND r.request_key='monthly:'||p.period AND p.seconds IS NOT NULL`, uid, key, token)
		return err
	})
}

// A known unavailable copy can be skipped without spending an allowance.
// An unchecked comparison stays absent and preserves the ordering barrier.
const copyUnavailable = -2.0

func (s *Store) checkCovered(ctx context.Context, a queue.Admitting, plan AudioPlan, recorded map[session.IdempotencyKey]float64) (waitingCopies, error) {
	var keys []string
	for key, seconds := range recorded {
		if seconds == 0 {
			keys = append(keys, string(key))
		}
	}
	if len(keys) == 0 {
		return waitingCopies{}, nil
	}
	limit := CoverReleaseSeconds
	if plan.metered() {
		limit = min(limit, float64(plan.Claim.Seconds))
	}
	allowed, err := s.checkWaiting(ctx, a, keys, true, limit)
	if err != nil {
		return nil, err
	}
	for _, key := range keys {
		if allowed[key] <= 0 {
			recorded[session.IdempotencyKey(key)] = copyUnavailable
		}
	}
	return allowed, nil
}
