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

// CustodyCounts bounds the active-set join and refuses truncated totals.
func (s *Store) CustodyCounts(ctx context.Context, now time.Time) (Custody, error) {
	var v Custody
	var scanned int64
	err := s.pool.QueryRow(ctx, `WITH retained AS MATERIALIZED (
 SELECT c.uid,c.received_at,c.session_id,c.metadata->>'paid_until' AS paid_until
 FROM session_chunks c
 WHERE c.state IN ('pending','reserved') AND c.object_uri IS NOT NULL
 AND c.received_at<$1::timestamptz-interval '2 hours' LIMIT 100001
 )
 SELECT (SELECT count(*) FROM retained),
 count(DISTINCT c.uid) FILTER(WHERE c.received_at<$1-interval '24 hours'
 AND c.paid_until::bigint>extract(epoch FROM $1)),
 count(DISTINCT c.uid) FILTER(WHERE s.conversation_id IS NULL)
 FROM retained c JOIN sessions s USING(uid,session_id) WHERE `+visibleSession, now).Scan(&scanned, &v.PaidOverDay, &v.WithoutConversation)
	if err != nil {
		return Custody{}, err
	}
	if scanned > 100000 {
		return Custody{}, errors.New("session custody scan exceeded its bound")
	}
	return v, nil
}
