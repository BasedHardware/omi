package sessionstore

import (
	"context"
	"encoding/json"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const noActiveChunks = `NOT EXISTS(SELECT 1 FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id
    AND c.state IN ('pending','reserved'))`

// A previous GPU attempt may have heard speech. Older workers did not
// preserve that evidence. Never use a retried empty GPU answer as proof
// of silence, including a revision an older worker has already assigned.
const heardOnCopy = `COALESCE(c.metadata->'gpu_heard_generation'=to_jsonb(c.object_generation),false)`
const deferredOnCopy = `COALESCE(c.metadata->'gpu_deferred_generation'=to_jsonb(c.object_generation),false)`
const retriedEmptyGPU = `(c.kind='native_record' AND COALESCE(c.route,'')='gpu' AND c.result IS NULL
 AND (c.attempts>1 OR (c.object_generation IS NULL AND COALESCE(c.metadata ?| ARRAY['gpu_heard_generation','gpu_deferred_generation','gpu_held_generation','gpu_terminal_empty_generation'],false))
 OR ` + heardOnCopy + ` OR ` + deferredOnCopy + `
 OR COALESCE(c.metadata->'gpu_held_generation'=to_jsonb(c.object_generation),false)
 OR COALESCE(c.metadata->'gpu_terminal_empty_generation'=to_jsonb(c.object_generation),false)
 OR COALESCE(c.metadata->'speech_detected_no_text'='true'::jsonb,false)))`

// A successful native result has text or a settlement revision for silence.
func publishableRecord(notices bool) string {
	const settled = `c.state='complete' AND (c.result IS NOT NULL OR c.result_revision IS NOT NULL)
 AND NOT COALESCE(c.metadata ? 'phone_retry_blocked',false)`
	if notices {
		return settled + ` AND NOT ` + retriedEmptyGPU
	}
	return settled
}

func allReplaced(notices bool) string {
	return `NOT EXISTS(SELECT FROM session_chunks c WHERE c.uid=s.uid AND c.session_id=s.session_id AND NOT (` + publishableRecord(notices) + `))`
}

// promotionDue is a finished native recording whose every chunk settled and
// whose latest revision is published, but whose Finish is not yet promoted.
func promotionDue(notices bool) string {
	return `s.kind='native_record' AND s.finish IS NOT NULL AND s.finished_at IS NULL
 AND s.deleted_at IS NULL AND s.empty_at IS NULL AND s.conversation_id IS NOT NULL
 AND s.dirty_since IS NULL AND s.revision=s.flushed AND s.revision>0 AND ` + allReplaced(notices)
}

// PromotionTarget is a finished recording due for promotion, with the Finish
// it was listed under.
type PromotionTarget struct {
	UID, ID string
	Finish  session.Finish
}

func promotionTargetsSQL(notices bool) string {
	return `SELECT uid,session_id,finish FROM sessions s WHERE ` + promotionDue(notices) + " AND " + recordEligible + `
		ORDER BY last_chunk_at,uid,session_id LIMIT $1`
}

// PromotionTargets lists finished, drained and published native recordings
// whose Finish has not been promoted.
func (s *Store) PromotionTargets(ctx context.Context, limit int) ([]PromotionTarget, error) {
	rows, err := s.pool.Query(ctx, promotionTargetsSQL(s.FinishUnavailable), limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (PromotionTarget, error) {
		var out PromotionTarget
		var raw []byte
		if err := row.Scan(&out.UID, &out.ID, &raw); err != nil {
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
	tag, err := s.pool.Exec(ctx, `UPDATE sessions s SET finished_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2 AND finish=$3::jsonb AND `+promotionDue(s.FinishUnavailable)+` AND `+recordPermission, a.Tenant(), id, string(raw))
	return tag.RowsAffected() == 1, err
}

// Native silence carries a publication revision but no text. Only a fully
// publishable set of siblings proves a Finish under the session lock.
func (s *Store) publicationFilter(ctx context.Context, tx pgx.Tx, row *session.Session) (string, error) {
	if row.Kind != session.NativeRecord {
		return transcribed, nil
	}
	if row.Drained {
		err := tx.QueryRow(ctx, `SELECT `+allReplaced(s.FinishUnavailable)+` FROM sessions s WHERE s.uid=$1 AND s.session_id=$2`, row.UID, row.ID).Scan(&row.Drained)
		return publishableRecord(s.FinishUnavailable), err
	}
	return publishableRecord(s.FinishUnavailable), nil
}
