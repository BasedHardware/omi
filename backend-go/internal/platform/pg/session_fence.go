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

// SessionUploadRefusal matches an owner who may add no audio. Cloud sync off sets purge_staging
// without refused: audio accepted before it is still transcribed and published.
const SessionUploadRefusal = "(refused OR purge_staging)"

// SessionUploadBlocked is SessionCaptureBlocked for new audio.
func SessionUploadBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (bool, error) {
	return captureBlocked(ctx, tx, uid, spans, gap, SessionUploadRefusal)
}

// SessionCaptureBlocked reads session privacy fences while the caller holds the
// tenant's shared erasure barrier.
func SessionCaptureBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (bool, error) {
	return captureBlocked(ctx, tx, uid, spans, gap, "refused")
}

func captureBlocked(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64, refusal string) (bool, error) {
	starts, ends, targets, keys := captureColumns(spans)
	var erased bool
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND `+refusal+`)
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

// SessionCaptureRefusal explains a capture that SessionUploadBlocked refused, in the same
// transaction. final means a recorded deletion covers it: a purge names it, or its time meets a
// purge that is already fenced. owner means the owner is refused. Neither means that only
// purges with no fence yet stand in the way. It never decides whether a capture is admitted.
func SessionCaptureRefusal(ctx context.Context, tx pgx.Tx, uid string, spans []SessionCapture, gap float64) (owner, final bool, err error) {
	starts, ends, targets, keys := captureColumns(spans)
	err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_owner_privacy WHERE uid=$1 AND `+SessionUploadRefusal+`),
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

// LockSessions locks one owner's sessions in the order given, which is session.LockOrder's.
func LockSessions(ctx context.Context, tx pgx.Tx, uid string, ids []string) error {
	if len(ids) == 0 {
		return nil
	}
	_, err := tx.Exec(ctx, `SELECT FROM unnest($2::text[]) WITH ORDINALITY AS o(id,place) JOIN sessions s ON s.session_id=o.id
		WHERE s.uid=$1 ORDER BY o.place FOR NO KEY UPDATE OF s`, uid, ids)
	return err
}
