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

type Lease struct {
	Chunk session.Chunk
	Token int64
	Until time.Time
}

func (l Lease) Reservation() string { return strconv.FormatInt(l.Token, 10) }

// Claim selects the oldest eligible session and claims a capture-ordered
// batch from that session in one statement on the database clock.
func (s *Store) Claim(ctx context.Context, route session.Route, limit int, maxSeconds float64, lease time.Duration) ([]Lease, error) {
	return s.claim(ctx, route, limit, limit, maxSeconds, lease)
}

func (s *Store) ClaimGPU(ctx context.Context, limit, backfill int, maxSeconds float64, lease time.Duration) ([]Lease, error) {
	return s.claim(ctx, session.GPU, limit, backfill, maxSeconds, lease)
}

func (s *Store) claim(ctx context.Context, route session.Route, limit, backfill int, maxSeconds float64, lease time.Duration) ([]Lease, error) {
	rows, err := s.pool.Query(ctx, `WITH seed AS (
		SELECT c.uid,c.session_id,COALESCE(c.metadata->'fresh'='true'::jsonb,false) AS fresh
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE s.deleted_at IS NULL AND c.route=$1 AND c.capture_end_s-c.capture_start_s <= $3
		  AND c.ready_at <= statement_timestamp() AND c.authorized_at IS NULL
		  AND (c.state='pending' OR (c.state='reserved' AND c.lease_until<=statement_timestamp()))
		AND ($5::int>0 OR c.metadata->'fresh'='true'::jsonb)
		ORDER BY fresh DESC,c.received_at,c.chunk_key LIMIT 1
	), packed AS (
		SELECT c.uid,c.chunk_key FROM session_chunks c JOIN seed USING(uid,session_id)
		WHERE c.route=$1 AND c.capture_end_s-c.capture_start_s <= $3
		  AND c.ready_at <= statement_timestamp() AND c.authorized_at IS NULL
		  AND (c.state='pending' OR (c.state='reserved' AND c.lease_until<=statement_timestamp()))
		AND COALESCE(c.metadata->'fresh'='true'::jsonb,false)=seed.fresh
		ORDER BY c.capture_start_s,c.chunk_key
		LIMIT (SELECT CASE WHEN fresh THEN $2::int ELSE LEAST($2::int,$5::int) END FROM seed)
		FOR UPDATE OF c SKIP LOCKED
	), claimed AS (
		UPDATE session_chunks c SET state='reserved',reservation=nextval('session_claim_token')::text,
		  reserved_at=statement_timestamp(),lease_until=statement_timestamp()+$4::bigint*interval '1 microsecond'
		FROM packed p WHERE c.uid=p.uid AND c.chunk_key=p.chunk_key
		RETURNING c.*
	)
	SELECT `+chunkColumns+`,c.reservation::bigint,c.lease_until FROM claimed c ORDER BY c.capture_start_s,c.chunk_key`,
		route, limit, maxSeconds, lease.Microseconds(), backfill)
	if err != nil {
		return nil, err
	}
	out := make([]Lease, 0, limit)
	defer rows.Close()
	for rows.Next() {
		var row Lease
		dest := append(chunkFields(&row.Chunk), &row.Token, &row.Until)
		if err := rows.Scan(dest...); err != nil {
			return nil, err
		}
		out = append(out, row)
	}
	return out, rows.Err()
}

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

// Authorize is a one-shot grant. A repeated call, including a retry after an
// ambiguous response, cannot return another grant.
func (s *Store) Authorize(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks c SET authorized_at=statement_timestamp()
		FROM sessions s WHERE c.uid=$1 AND c.chunk_key=$2 AND c.reservation=$3 AND c.state='reserved'
		  AND c.lease_until>statement_timestamp() AND c.authorized_at IS NULL
		  AND s.uid=c.uid AND s.session_id=c.session_id AND s.deleted_at IS NULL`,
		a.Tenant(), key, token)
	return tag.RowsAffected() == 1, err
}

// Release can only reopen a reservation that never crossed the paid boundary.
func (s *Store) Release(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string, after time.Duration) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	tag, err := s.pool.Exec(ctx, `UPDATE session_chunks SET state='pending',reservation=NULL,reserved_at=NULL,
		lease_until=NULL,ready_at=statement_timestamp()+$4::bigint*interval '1 microsecond'
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND state='reserved' AND authorized_at IS NULL`,
		a.Tenant(), key, token, after.Microseconds())
	return tag.RowsAffected() == 1, err
}

// SettlementState separates a successful prior commit from a stale token before
// adapters read an object that a prior completion may already have deleted.
func (s *Store) SettlementState(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, token string) (settled bool, err error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	err = s.pool.QueryRow(ctx, `SELECT settled_at IS NOT NULL FROM session_chunks
		WHERE uid=$1 AND chunk_key=$2 AND reservation=$3 AND authorized_at IS NOT NULL`,
		a.Tenant(), key, token).Scan(&settled)
	if errors.Is(err, pgx.ErrNoRows) {
		err = session.ErrLease
	}
	return settled, err
}
