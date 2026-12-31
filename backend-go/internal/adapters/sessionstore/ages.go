package sessionstore

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Ages is a fleet-wide sample of how long Go Batch audio has waited, in seconds,
// and how much audio is held. Zero means nothing is waiting.
type Ages struct {
	// UnpublishedSession is the age of the oldest session the publication loop owes work, by the
	// same filter and order it uses (session_publication_targets), from its last result or chunk.
	UnpublishedSession float64
	// ReadyChunk is the age since receipt of the oldest chunk a claim could take now: it passes the
	// claim's own predicate (claimable), so deleted, privacy-refused, entitlement-held, exhausted
	// and still-leased chunks are not counted.
	ReadyChunk float64
	// HeldChunk is the age of the oldest chunk the owner's allowance holds (heldChunk, visible).
	// A parked chunk is measured back from its deadline, stamped six days after the earlier of
	// admission and staging; an entitlement-held GPU chunk from receipt.
	HeldChunk float64
	// HeldAudioSeconds is the capture audio of held chunks, a lower bound when HeldTruncated.
	HeldAudioSeconds float64
	HeldTruncated    bool
}

// heldAudioScan caps each held-audio sum so a pass reads at most this many rows per kind.
const heldAudioScan = 250000

// vendorClaimSeconds is the longest chunk a vendor worker claims (runVendor).
const vendorClaimSeconds = 7200.0

const unpublishedAgeSQL = `SELECT extract(epoch FROM $1::timestamptz-COALESCE(s.last_result_at,s.last_chunk_at))::float8
 FROM session_publication_targets($1,1) t JOIN sessions s ON s.uid=t.uid AND s.session_id=t.session_id`

// unusedClaimArgs types the claim parameters this read does not use.
const unusedClaimArgs = ` AND $4::bigint IS NOT NULL AND $5::int IS NOT NULL`

// One probe per route and freshness class: session_claim_lane in receipt order, stopping at the
// first chunk that passes claimable. $2 is the freshness class, $7 the sample time.
const readyAgeSQL = `SELECT extract(epoch FROM $7::timestamptz-c.received_at)::float8
 FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE ` + claimable + ` AND ` + fresh + `=$2` + unusedClaimArgs + `
 ORDER BY c.received_at LIMIT 1`

const heldJoin = ` FROM session_chunks c JOIN sessions s USING(uid,session_id) JOIN queue_tenants t ON t.uid=c.uid COLLATE "default"
 WHERE ` + heldChunk + ` AND ` + visibleSession

// Parked chunks (a deadline is stamped) are read through session_unfunded_expiry, and
// entitlement-held GPU chunks through session_claim_lane. $1 is the sample time.
const (
	parkedHeldAgeSQL = `SELECT extract(epoch FROM $1::timestamptz-(c.allowance_deadline-interval '6 days'))::float8` + heldJoin +
		` AND c.allowance_deadline IS NOT NULL ORDER BY c.allowance_deadline LIMIT 1`
	entitledHeldAgeSQL = `SELECT extract(epoch FROM $1::timestamptz-c.received_at)::float8` + heldJoin +
		` AND c.allowance_deadline IS NULL AND c.ready_at<'infinity' AND c.route='gpu' ORDER BY c.received_at LIMIT 1`
	parkedHeldTotalSQL = `SELECT COALESCE(sum(d),0)::float8,count(*) FROM (SELECT c.capture_end_s-c.capture_start_s AS d` + heldJoin +
		` AND c.allowance_deadline IS NOT NULL LIMIT $1) x`
	entitledHeldTotalSQL = `SELECT COALESCE(sum(d),0)::float8,count(*) FROM (SELECT c.capture_end_s-c.capture_start_s AS d` + heldJoin +
		` AND c.allowance_deadline IS NULL AND c.ready_at<'infinity' AND c.route='gpu' LIMIT $1) x`
)

// AgeSample reads the three oldest ages and the held audio. Every statement is an index range read
// that stops at its first match or its row cap. gpuAttempts is the GPU attempt cap, as in RouteDepths.
func (s *Store) AgeSample(ctx context.Context, now time.Time, gpuAttempts int) (Ages, error) {
	var a Ages
	var err error
	if a.UnpublishedSession, err = s.unpublishedAge(ctx, now); err != nil {
		return Ages{}, err
	}
	if a.ReadyChunk, err = s.readyAge(ctx, now, gpuAttempts); err != nil {
		return Ages{}, err
	}
	if a.HeldChunk, err = s.heldAge(ctx, now); err != nil {
		return Ages{}, err
	}
	for _, q := range []string{parkedHeldTotalSQL, entitledHeldTotalSQL} {
		var seconds float64
		var n int64
		if err = s.pool.QueryRow(ctx, q, heldAudioScan+1).Scan(&seconds, &n); err != nil {
			return Ages{}, err
		}
		a.HeldAudioSeconds += seconds
		a.HeldTruncated = a.HeldTruncated || n > heldAudioScan
	}
	return a, nil
}

func (s *Store) unpublishedAge(ctx context.Context, now time.Time) (float64, error) {
	var age float64
	rows, err := s.pool.Query(ctx, unpublishedAgeSQL, now)
	if err != nil {
		return 0, err
	}
	defer rows.Close()
	if rows.Next() {
		if err = rows.Scan(&age); err != nil {
			return 0, err
		}
	}
	return max(age, 0), rows.Err()
}

// readyAge is the oldest chunk a claim could take, across routes and freshness classes.
func (s *Store) readyAge(ctx context.Context, now time.Time, gpuAttempts int) (float64, error) {
	var oldest float64
	for _, route := range []session.Route{session.GPU, session.Modulate, session.Soniox, session.Cohere} {
		attempts := DefaultMaxAttempts
		if route == session.GPU {
			attempts = gpuAttempts
		}
		if route == session.Cohere {
			attempts = cohereAttempts
		}
		for _, freshClass := range []bool{true, false} {
			age, found, err := s.firstAge(ctx, readyAgeSQL, route, freshClass, vendorClaimSeconds, 0, 0, attempts, now)
			if err != nil {
				return 0, err
			}
			if found {
				oldest = max(oldest, age)
			}
		}
	}
	return oldest, nil
}

func (s *Store) heldAge(ctx context.Context, now time.Time) (float64, error) {
	var oldest float64
	for _, q := range []string{parkedHeldAgeSQL, entitledHeldAgeSQL} {
		age, found, err := s.firstAge(ctx, q, nil, nil, nil, nil, nil, nil, now)
		if err != nil {
			return 0, err
		}
		if found {
			oldest = max(oldest, age)
		}
	}
	return oldest, nil
}

// firstAge runs a one-row age query. The ready probe takes seven arguments; the held probes take
// the sample time alone, passed as the last of args.
func (s *Store) firstAge(ctx context.Context, q string, route, freshClass, maxSeconds, a4, a5, attempts any, now time.Time) (float64, bool, error) {
	args := []any{now}
	if route != nil {
		args = []any{route, freshClass, maxSeconds, a4, a5, attempts, now}
	}
	rows, err := s.pool.Query(ctx, q, args...)
	if err != nil {
		return 0, false, err
	}
	defer rows.Close()
	var age float64
	if !rows.Next() {
		return 0, false, rows.Err()
	}
	if err := rows.Scan(&age); err != nil {
		return 0, false, err
	}
	return age, true, nil
}
