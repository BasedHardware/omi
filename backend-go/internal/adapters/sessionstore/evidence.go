package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Evidence is one published piece, with what decides whether its words and audio may still be used.
type Evidence struct {
	Chunk        session.Chunk
	Conversation string
	// Refused means the owner, the conversation or the session was deleted or is being purged, or the
	// owner turned cloud sync off, now or when the piece's audio was settled.
	Refused bool
	// Expired means the source audio was deleted, or its deletion is scheduled or due by age.
	Expired bool
}

// Evidence returns the owner's published pieces among keys, in key order. A piece that is unknown,
// belongs to someone else or is not in its conversation yet is left out.
func (s *Store) Evidence(ctx context.Context, a queue.Admitting, keys []string) ([]Evidence, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, "SELECT "+chunkColumns+`,s.conversation_id,NOT (`+visibleSession+`) OR c.audio_state IS NOT DISTINCT FROM 'sync_off'
			OR EXISTS (SELECT FROM session_owner_privacy o WHERE o.uid=c.uid AND o.purge_staging),
		c.object_uri IS NULL OR c.staging_purge_at IS NOT NULL OR c.staging_purge_if_refused_at IS NOT NULL OR NOT (`+preservedChunk+` OR `+copyKept+`)
		FROM session_chunks c JOIN sessions s USING (uid,session_id)
		WHERE c.uid=$1 AND c.chunk_key=ANY($2) AND `+transcribed+`
		AND s.conversation_id<>'' AND s.flushed>0 AND COALESCE(c.result_revision,0)<=s.flushed
		ORDER BY c.chunk_key`, a.Tenant(), keys)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (Evidence, error) {
		var e Evidence
		return e, r.Scan(append(chunkFields(&e.Chunk), &e.Conversation, &e.Refused, &e.Expired)...)
	})
}
