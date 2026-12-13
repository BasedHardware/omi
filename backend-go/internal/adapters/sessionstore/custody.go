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
	var active, unlinked int64
	err := s.pool.QueryRow(ctx, `WITH active AS MATERIALIZED (
 SELECT c.uid,c.session_id,c.metadata->>'paid_until' AS paid_until
 FROM session_chunks c
 WHERE c.state IN ('pending','reserved') AND c.object_uri IS NOT NULL
 AND c.received_at<$1::timestamptz-interval '24 hours' LIMIT 100001
 ), unlinked AS MATERIALIZED (
 SELECT uid,session_id,conversation_id,target_conversation_id,deleted_at
 FROM sessions WHERE conversation_id IS NULL AND deleted_at IS NULL
 LIMIT 100001
 )
 SELECT (SELECT count(*) FROM active), (SELECT count(*) FROM unlinked),
 (SELECT count(DISTINCT c.uid) FROM active c JOIN sessions s USING(uid,session_id)
 WHERE c.paid_until::bigint>extract(epoch FROM $1) AND `+visibleSession+`),
 (SELECT count(DISTINCT s.uid) FROM unlinked s WHERE EXISTS (
 SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
 AND c.object_uri IS NOT NULL AND c.received_at<$1-interval '2 hours'
 AND `+visibleSession+`))`, now).Scan(&active, &unlinked, &v.PaidOverDay, &v.WithoutConversation)
	if err != nil {
		return Custody{}, err
	}
	if active > 100000 || unlinked > 100000 {
		return Custody{}, errors.New("session custody scan exceeded its bound")
	}
	return v, nil
}
