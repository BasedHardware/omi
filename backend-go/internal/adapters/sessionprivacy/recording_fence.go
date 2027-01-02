package sessionprivacy

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// ErrRecordingFenced is a privacy refusal, as opposed to a failed read.
var ErrRecordingFenced = errors.New("recording privacy fence")

// CheckRecordingParts keeps unbounded deletions fenced for late audio. A
// recording entirely after a completed conversation purge is disjoint in time.
// SessionUploadBlocked still checks every target against the deleted IDs.
func CheckRecordingParts(ctx context.Context, tx pgx.Tx, uid string, spans []Capture) error {
	blocked, err := pg.SessionUploadBlocked(ctx, tx, uid, spans, 0)
	if err != nil {
		return err
	}
	if !blocked && len(spans) > 0 {
		start := spans[0].Start
		for _, span := range spans[1:] {
			start = min(start, span.Start)
		}
		err = tx.QueryRow(ctx, `SELECT EXISTS(SELECT FROM session_privacy_purges WHERE uid=$1
 AND (conversation_id='' OR (conversation_id NOT LIKE 'chunk/%'
      AND (capture_start_s IS NULL OR capture_end_s IS NULL)
      AND (finished_at IS NULL OR capture_start_s IS NOT NULL OR capture_end_s IS NOT NULL
           OR extract(epoch FROM finished_at)::float8 >= $2))))`, uid, start).Scan(&blocked)
		if err != nil {
			return err
		}
	}
	if blocked || len(spans) == 0 {
		return ErrRecordingFenced
	}
	return nil
}
