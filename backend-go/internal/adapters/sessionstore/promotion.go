package sessionstore

import (
	"context"
	"encoding/json"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// promotionDue is a finished native recording whose every chunk settled and
// whose latest revision is published, but whose Finish is not yet promoted.
const promotionDue = `s.kind='native_record' AND s.finish IS NOT NULL AND s.finished_at IS NULL
 AND s.deleted_at IS NULL AND s.empty_at IS NULL AND s.conversation_id IS NOT NULL
 AND s.dirty_since IS NULL AND s.revision=s.flushed AND s.revision>0 AND ` + noActiveChunks

// PromotionTarget is a finished recording due for promotion, with the Finish
// it was listed under.
type PromotionTarget struct {
	PromotionCursor
	Finish session.Finish
}

// PromotionCursor follows the promotion index, including ties across tenants.
type PromotionCursor struct {
	LastChunk time.Time
	UID, ID   string
}

const promotionTargetsSQL = `SELECT uid,session_id,finish,last_chunk_at FROM sessions s WHERE ` + promotionDue + `
 AND (last_chunk_at,uid,session_id) > ($2,$3,$4)
		ORDER BY last_chunk_at,uid,session_id LIMIT $1`

// PromotionTargets lists finished, drained and published native recordings
// whose Finish has not been promoted.
func (s *Store) PromotionTargets(ctx context.Context, limit int, after PromotionCursor) ([]PromotionTarget, error) {
	rows, err := s.pool.Query(ctx, promotionTargetsSQL, limit, after.LastChunk, after.UID, after.ID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (PromotionTarget, error) {
		var out PromotionTarget
		var raw []byte
		if err := row.Scan(&out.UID, &out.ID, &raw, &out.LastChunk); err != nil {
			return out, err
		}
		if json.Unmarshal(raw, &out.Finish) != nil {
			return out, session.ErrInvalid
		}
		return out, nil
	})
}

// PromoteFinished is RecordFinished restricted to a recording whose latest
// revision is published with every chunk settled. A chunk admitted, or a
// later Finish recorded, after the target was listed leaves it unpromoted.
func (s *Store) PromoteFinished(ctx context.Context, a queue.Admitting, id string, finish session.Finish) (bool, error) {
	if err := a.Err(); err != nil {
		return false, err
	}
	raw, err := json.Marshal(finish)
	if err != nil {
		return false, err
	}
	if allowed, readErr := s.finishAllowed(ctx, a, id, string(raw)); readErr != nil || !allowed {
		return false, readErr
	}
	tag, err := s.pool.Exec(ctx, `UPDATE sessions s SET finished_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2 AND finish=$3::jsonb AND `+promotionDue, a.Tenant(), id, string(raw))
	return tag.RowsAffected() == 1, err
}
