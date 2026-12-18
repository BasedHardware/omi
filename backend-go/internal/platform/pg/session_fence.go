package pg

import (
	"context"

	"github.com/jackc/pgx/v5"
)

// SessionPrivacyLockKey scopes staging and deletion to one session owner.
const SessionPrivacyLockKey = "hashtextextended($1, 118734921)"

// SessionCapture identifies the capture range and any explicit conversation.
type SessionCapture struct {
	Start, End float64
	Target     string
}

// SessionCaptureBlocked reads session privacy fences while the caller holds the
// tenant's shared erasure barrier.
func SessionCaptureBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (bool, error) {
	starts, ends := make([]float64, len(spans)), make([]float64, len(spans))
	targets := make([]string, len(spans))
	for i, span := range spans {
		starts[i], ends[i], targets[i] = span.Start, span.End, span.Target
	}
	var erased bool
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
		OR EXISTS (SELECT FROM session_privacy_purges p
			CROSS JOIN unnest($2::double precision[], $3::double precision[], $5::text[]) AS span(start_s, end_s, target)
            WHERE p.uid=$1 AND ((span.target<>'' AND span.target=p.conversation_id)
                OR (span.target='' AND p.conversation_id<>'' AND (
                    p.fenced_at IS NULL AND (p.capture_start_s IS NULL OR p.capture_end_s IS NULL)
                    OR p.capture_start_s <= span.end_s+$4 AND p.capture_end_s >= span.start_s-$4))))`,
		uid, starts, ends, gap, targets).Scan(&erased)
	return erased, err
}
