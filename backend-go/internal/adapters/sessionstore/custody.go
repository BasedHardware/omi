package sessionstore

import (
	"context"
	"errors"
	"time"
)

// Custody reports owner counts, never identifiers. Paid refers to the verified
// plan at intake whose term still covers the observation, not vendor spend.
type Custody struct {
	PaidOverDay         int64
	WithoutConversation int64
}

// custodyPageRows is the most rows one query reads. A pass is a walk of pages in
// index order, so no statement grows with the backlog.
const custodyPageRows = 5000

// custodyPageLimit bounds a pass: 1,200 pages cover six million outstanding chunks or
// unlinked sessions. A longer walk fails loudly instead of reporting a partial count.
const custodyPageLimit = 1200

// custodyBounds is the page size and page limit of a walk. The zero value is the production bound.
type custodyBounds struct {
	rows  int64
	limit int
}

func (s *Store) custodyBounds() (rows int64, limit int) {
	if s.custody.rows > 0 {
		return s.custody.rows, s.custody.limit
	}
	return custodyPageRows, custodyPageLimit
}

// ErrCustodyScanBound reports a backlog larger than custodyPageLimit pages.
var ErrCustodyScanBound = errors.New("session custody scan exceeded its bound")

// activeCustodyPage reads one page of outstanding chunks older than 24 hours in
// received_at order (session_unprocessed_age) and returns whether another page follows, the
// page's last position, and the owners among its rows that hold a paid plan. It reads one row
// beyond the page, so a backlog of exactly one page never costs an empty second read.
const activeCustodyPage = `WITH look AS MATERIALIZED (
 SELECT c.uid,c.chunk_key,c.session_id,c.received_at,c.metadata->>'paid_until' AS paid_until
 FROM session_chunks c
 WHERE c.state IN ('pending','reserved') AND c.object_uri IS NOT NULL
 AND c.received_at>=$2 AND (c.received_at>$2 OR (c.uid,c.chunk_key)>($3,$4))
 AND c.received_at<$1::timestamptz-interval '24 hours'
 ORDER BY c.received_at,c.uid,c.chunk_key LIMIT $5::bigint+1
 ), page AS MATERIALIZED (
 SELECT * FROM look ORDER BY received_at,uid,chunk_key LIMIT $5
 )
 SELECT (SELECT count(*) FROM look)>$5::bigint,
 (SELECT received_at FROM page ORDER BY received_at DESC,uid DESC,chunk_key DESC LIMIT 1),
 COALESCE((SELECT uid FROM page ORDER BY received_at DESC,uid DESC,chunk_key DESC LIMIT 1),''),
 COALESCE((SELECT chunk_key FROM page ORDER BY received_at DESC,uid DESC,chunk_key DESC LIMIT 1),''),
 ARRAY(SELECT DISTINCT c.uid FROM page c JOIN sessions s USING(uid,session_id)
 WHERE c.paid_until::bigint>extract(epoch FROM $1::timestamptz) AND ` + visibleSession + `)`

// unlinkedCustodyPage reads one page of sessions without a conversation in primary-key order
// (session_unlinked), with the same one-row lookahead, and returns the owners among them with
// retained audio older than two hours.
const unlinkedCustodyPage = `WITH look AS MATERIALIZED (
 SELECT uid,session_id,conversation_id,target_conversation_id,deleted_at
 FROM sessions WHERE conversation_id IS NULL AND deleted_at IS NULL AND (uid,session_id)>($2,$3)
 ORDER BY uid,session_id LIMIT $4::bigint+1
 ), page AS MATERIALIZED (
 SELECT * FROM look ORDER BY uid,session_id LIMIT $4
 )
 SELECT (SELECT count(*) FROM look)>$4::bigint,
 COALESCE((SELECT uid FROM page ORDER BY uid DESC,session_id DESC LIMIT 1),''),
 COALESCE((SELECT session_id FROM page ORDER BY uid DESC,session_id DESC LIMIT 1),''),
 ARRAY(SELECT DISTINCT s.uid FROM page s WHERE EXISTS (
 SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
 AND c.object_uri IS NOT NULL AND c.received_at<$1::timestamptz-interval '2 hours'
 AND ` + visibleSession + `))`

// CustodyCounts counts owners, not chunks, so each gauge is a distinct-owner set
// merged across bounded pages. A page is an index range scan of at most
// custodyPageRows rows, so the cost grows with the backlog only in the number of
// pages, never in one statement. A backlog beyond custodyPageLimit pages is an
// error, never a silent undercount. Rows that change state mid-pass are read at
// the state the page saw; the counts are a gauge, not a ledger.
func (s *Store) CustodyCounts(ctx context.Context, now time.Time) (Custody, error) {
	paid := map[string]struct{}{}
	missing := map[string]struct{}{}
	pageRows, pageLimit := s.custodyBounds()
	from, fromUID, fromKey := time.Time{}, "", ""
	for pages := 0; ; pages++ {
		if pages >= pageLimit {
			return Custody{}, ErrCustodyScanBound
		}
		var more bool
		var last *time.Time
		var lastUID, lastKey string
		var owners []string
		if err := s.pool.QueryRow(ctx, activeCustodyPage, now, from, fromUID, fromKey, pageRows).Scan(&more, &last, &lastUID, &lastKey, &owners); err != nil {
			return Custody{}, err
		}
		for _, uid := range owners {
			paid[uid] = struct{}{}
		}
		if !more || last == nil {
			break
		}
		from, fromUID, fromKey = *last, lastUID, lastKey
	}
	uid, sid := "", ""
	for pages := 0; ; pages++ {
		if pages >= pageLimit {
			return Custody{}, ErrCustodyScanBound
		}
		var more bool
		var owners []string
		var lastUID, lastSID string
		if err := s.pool.QueryRow(ctx, unlinkedCustodyPage, now, uid, sid, pageRows).Scan(&more, &lastUID, &lastSID, &owners); err != nil {
			return Custody{}, err
		}
		for _, o := range owners {
			missing[o] = struct{}{}
		}
		if !more {
			break
		}
		uid, sid = lastUID, lastSID
	}
	return Custody{PaidOverDay: int64(len(paid)), WithoutConversation: int64(len(missing))}, nil
}
