package sessionstore

import (
	"context"
	"time"
)

// Ages is a fleet-wide sample of how long Go Batch audio has waited, in seconds,
// and how much audio is held. Zero means nothing is waiting.
type Ages struct {
	// UnpublishedSession is the age of the oldest session the publication loop owes work, by the
	// same filter and order it uses (session_publication_targets), from its last result or chunk.
	UnpublishedSession float64
	// ReadyChunk is the age since receipt of the oldest pending chunk a worker may claim now.
	ReadyChunk float64
	// HeldChunk is the age of the oldest chunk parked for an allowance or funding. Parking stamps a
	// deadline six days after the earlier of admission and staging, so age is measured back from it.
	HeldChunk float64
	// HeldAudioSeconds is the capture audio of held chunks, a lower bound when HeldTruncated.
	HeldAudioSeconds float64
	HeldTruncated    bool
}

// heldAudioScan caps the held-audio sum so a pass reads at most this many rows.
const heldAudioScan = 500000

const unpublishedAgeSQL = `SELECT extract(epoch FROM $1::timestamptz-COALESCE(s.last_result_at,s.last_chunk_at))::float8
 FROM session_publication_targets($1,1) t JOIN sessions s ON s.uid=t.uid AND s.session_id=t.session_id`

// Six probes of session_claim_lane, one per route and freshness class, each reading from the
// oldest entry until the first chunk that is ready now. Held and leased chunks are not in the index.
const readyAgeSQL = `SELECT COALESCE(max(extract(epoch FROM $1::timestamptz-x.received_at)),0)::float8
 FROM (VALUES ('gpu'),('modulate'),('soniox')) r(route)
 CROSS JOIN (VALUES (true),(false)) f(fresh)
 CROSS JOIN LATERAL (SELECT c.received_at FROM session_chunks c
 WHERE c.route=r.route AND COALESCE(c.metadata->'fresh'='true'::jsonb,false)=f.fresh
 AND c.state='pending' AND c.ready_at<'infinity' AND c.ready_at<=$1 AND c.allowance_deadline IS NULL
 AND c.authorized_at IS NULL AND c.object_uri IS NOT NULL
 ORDER BY c.received_at LIMIT 1) x`

// Both held reads use session_unfunded_expiry.
const heldAgeSQL = `SELECT COALESCE(max(extract(epoch FROM $1::timestamptz-(d-interval '6 days'))),0)::float8
 FROM (SELECT allowance_deadline AS d FROM session_chunks WHERE state='pending' AND allowance_deadline IS NOT NULL
 ORDER BY allowance_deadline LIMIT 1) x`

const heldTotalSQL = `SELECT COALESCE(sum(d),0)::float8,count(*) FROM (SELECT capture_end_s-capture_start_s AS d
 FROM session_chunks WHERE state='pending' AND allowance_deadline IS NOT NULL LIMIT $1) x`

// AgeSample reads the three oldest ages and the held audio. Every statement is an index range read
// that stops at its first match or its row cap, so cost does not grow with the backlog.
func (s *Store) AgeSample(ctx context.Context, now time.Time) (Ages, error) {
	var a Ages
	rows, err := s.pool.Query(ctx, unpublishedAgeSQL, now)
	if err != nil {
		return Ages{}, err
	}
	if rows.Next() {
		if err = rows.Scan(&a.UnpublishedSession); err != nil {
			rows.Close()
			return Ages{}, err
		}
	}
	rows.Close()
	if err = rows.Err(); err != nil {
		return Ages{}, err
	}
	if err = s.pool.QueryRow(ctx, readyAgeSQL, now).Scan(&a.ReadyChunk); err != nil {
		return Ages{}, err
	}
	if err = s.pool.QueryRow(ctx, heldAgeSQL, now).Scan(&a.HeldChunk); err != nil {
		return Ages{}, err
	}
	var held int64
	if err = s.pool.QueryRow(ctx, heldTotalSQL, heldAudioScan+1).Scan(&a.HeldAudioSeconds, &held); err != nil {
		return Ages{}, err
	}
	a.HeldTruncated = held > heldAudioScan
	a.UnpublishedSession, a.ReadyChunk, a.HeldChunk = max(a.UnpublishedSession, 0), max(a.ReadyChunk, 0), max(a.HeldChunk, 0)
	return a, nil
}
