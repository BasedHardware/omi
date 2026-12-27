package sessionstore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

const waitingUntilSQL = `SELECT COALESCE(ceil(extract(epoch FROM max(hidden_until))),0)::bigint FROM hidden_speech
	WHERE uid=$1 AND erase_asked_at IS NULL AND (capture_start_s<$3 AND capture_end_s>$2 OR session_id=ANY($4) OR conversations&&$4)`

const soundWaitsSQL = `SELECT EXISTS (SELECT FROM sessions s WHERE s.uid=$1 AND s.deleted_at IS NULL
	AND (s.session_id=ANY($2) OR s.conversation_id=ANY($2) OR s.target_conversation_id=ANY($2))
	AND (s.dirty_since>statement_timestamp()-interval '7 days' OR EXISTS (SELECT FROM session_chunks c
		WHERE c.uid=s.uid AND c.session_id=s.session_id AND (c.state IN ('pending','reserved')
			OR c.state='failed' AND c.object_uri IS NOT NULL AND c.settled_at>statement_timestamp()-interval '14 days'))))`

// HiddenUntil answers for a recording: the latest end of a wait for words that were hidden from it, from a recording
// merged into it, or in that time (zero is none), and whether sound of these recordings is still to be shown. The
// builder ends its part of the wait only after both (backend/database/conversations_v3_hidden_speech.py), because it
// can erase the whole recording. Sound that failed counts while its upload can still be taken up again.
func (s *Store) HiddenUntil(ctx context.Context, uid string, recordings []string, first, last float64) (until int64, sound bool, err error) {
	there, err := pg.HiddenSpeech(ctx, s.pool)
	if err == nil && there {
		err = s.pool.QueryRow(ctx, waitingUntilSQL, uid, first, last, recordings).Scan(&until)
	}
	if err == nil {
		err = s.pool.QueryRow(ctx, soundWaitsSQL, uid, recordings).Scan(&sound)
	}
	return until, sound, err
}
