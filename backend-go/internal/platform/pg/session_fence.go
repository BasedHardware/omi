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
	ChunkKey   string
}

// SessionCaptureBlocked reads session privacy fences while the caller holds the
// tenant's shared erasure barrier.
func SessionCaptureBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (bool, error) {
	starts, ends, targets, keys := captureColumns(spans)
	var erased bool
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused)
		OR EXISTS (SELECT FROM session_chunks c JOIN session_privacy_purges p
			ON p.uid=c.uid AND p.conversation_id=c.session_id
			WHERE c.uid=$1 AND c.chunk_key=ANY($6::text[]))
		OR EXISTS (SELECT FROM session_privacy_purges p
			CROSS JOIN unnest($2::double precision[], $3::double precision[], $5::text[]) AS span(start_s, end_s, target)
            WHERE p.uid=$1 AND ((span.target<>'' AND span.target=p.conversation_id)
                OR (span.target='' AND p.conversation_id<>'' AND (
                    p.fenced_at IS NULL AND (p.capture_start_s IS NULL OR p.capture_end_s IS NULL)
                    OR p.capture_start_s <= span.end_s+$4 AND p.capture_end_s >= span.start_s-$4))))`,
		uid, starts, ends, gap, targets, keys).Scan(&erased)
	return erased, err
}

// SessionCaptureRefusal explains a capture that SessionCaptureBlocked refused, in the same
// transaction. final means a recorded deletion covers it: a purge names it, or its time meets a
// purge that is already fenced. owner means the owner is refused. Neither means that only
// purges with no fence yet stand in the way. It never decides whether a capture is admitted.
func SessionCaptureRefusal(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (owner, final bool, err error) {
	starts, ends, targets, keys := captureColumns(spans)
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND refused),
		EXISTS (SELECT FROM session_chunks c JOIN session_privacy_purges p
			ON p.uid=c.uid AND p.conversation_id=c.session_id
			WHERE c.uid=$1 AND c.chunk_key=ANY($6::text[]))
		OR EXISTS (SELECT FROM session_privacy_purges p
			CROSS JOIN unnest($2::double precision[], $3::double precision[], $5::text[]) AS span(start_s, end_s, target)
			WHERE p.uid=$1 AND ((span.target<>'' AND span.target=p.conversation_id)
				OR (span.target='' AND p.conversation_id<>'' AND p.fenced_at IS NOT NULL
					AND p.capture_start_s <= span.end_s+$4 AND p.capture_end_s >= span.start_s-$4)))`,
		uid, starts, ends, gap, targets, keys).Scan(&owner, &final)
	return owner, final, err
}

func captureColumns(spans []SessionCapture) (starts, ends []float64, targets, keys []string) {
	starts, ends = make([]float64, len(spans)), make([]float64, len(spans))
	targets = make([]string, len(spans))
	for i, span := range spans {
		if span.ChunkKey != "" {
			keys = append(keys, span.ChunkKey)
		}
		starts[i], ends[i], targets[i] = span.Start, span.End, span.Target
	}
	return starts, ends, targets, keys
}

// CapturePadding recovers the original endpoints of a closed recording.
// For mixed and pre-migration ranges retain the widest possible interval.
const CapturePadding = `CASE WHEN p.capture_trimmed IS FALSE THEN 0 ELSE 120.5 END`

// captureDisposition refines a refusal by the older gap check. Only release
// a neighbour with proven disjoint bounds. A mixed batch stays with its sender.
func captureDisposition(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture) (exact, wait bool, err error) {
	starts, ends, targets, _ := captureColumns(spans)
	keys := make([]string, len(spans))
	for i, span := range spans {
		keys[i] = span.ChunkKey
	}
	err = tx.QueryRow(ctx, `WITH evidence AS (
 SELECT x.start=0 AND x.finish=0 AND x.target<>'' AS alias,
 EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=$1 AND p.conversation_id<>'' AND p.conversation_id=x.target)
 OR EXISTS (SELECT FROM session_chunks c JOIN session_privacy_purges p ON p.uid=c.uid AND p.conversation_id=c.session_id
 WHERE c.uid=$1 AND c.chunk_key=x.key) AS certain,
 x.target='' AND EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=$1 AND p.conversation_id<>'' AND (
 (p.fenced_at IS NULL AND (p.capture_start_s IS NULL OR p.capture_end_s IS NULL))
 OR (p.capture_start_s-`+CapturePadding+` < x.finish AND p.capture_end_s+`+CapturePadding+` > x.start)
 OR (x.start=x.finish AND p.capture_start_s-`+CapturePadding+` = x.start))) AS overlap
 FROM unnest($2::double precision[],$3::double precision[],$4::text[],$5::text[]) x(start,finish,target,key))
 SELECT COALESCE(bool_and(certain) FILTER(WHERE NOT alias),false),bool_or(certain OR overlap) FROM evidence`, uid, starts, ends, targets, keys).Scan(&exact, &wait)
	return
}

// CaptureFence is shared by the two admission boundaries and publication.
type CaptureFence struct {
	Mode    func(context.Context) string
	Observe func(stage, mode string)
}

// Current defaults to the existing behaviour for unwired stores.
func (f CaptureFence) Current(ctx context.Context) string {
	if f.Mode == nil {
		return "off"
	}
	return f.Mode(ctx)
}

// Blocks counts a shadow decision without changing the result.
func (f CaptureFence) Blocks(stage, mode string) bool {
	if mode == "off" {
		return false
	}
	if f.Observe != nil {
		f.Observe(stage, mode)
	}
	return mode != "shadow"
}

// Refine applies only to a blocked request. Preserve all owner and
// exact-identity refusals. A mixed request receives one retryable answer.
func (f CaptureFence) Refine(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, stage string, owner bool) (allow, wait bool, err error) {
	if owner {
		return false, false, nil
	}
	mode := f.Current(ctx)
	if mode == "off" {
		return false, false, nil
	}
	exact, blocked, err := captureDisposition(ctx, tx, uid, spans)
	if err != nil {
		return false, false, err
	}
	return !blocked && mode == "on", !exact && blocked && f.Blocks(stage, mode), nil
}
