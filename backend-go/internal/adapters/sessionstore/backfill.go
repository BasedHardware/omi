package sessionstore

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// BackfillReceipt binds the original server-held obligation to its committed upload.
type BackfillReceipt struct {
	Content             string            `json:"content_id"`
	Cancelled           bool              `json:"cancelled"`
	Terminal            bool              `json:"terminal,omitempty"`
	PurgeTerminal       bool              `json:"purge_terminal,omitempty"`
	Found               bool              `json:"found"`
	Handle              string            `json:"job_id"`
	Segments            int               `json:"segments"`
	Projected           bool              `json:"projected"`
	RemainingAudioSaved bool              `json:"remaining_audio_saved"`
	PurgedCount         int               `json:"purged_count"`
	AudioParts          map[string]string `json:"audio_parts"`
	Failed              bool              `json:"failed"`
	Seconds             float64           `json:"seconds"`
	Period              string            `json:"period"`
}

// Backfill reads all keys in the original manifest, including silent and failed
// chunks. A privacy purge accounts for its removed keys. Every surviving
// key on this handle must have an explicit save acknowledgement.
// Only the work that first inserted a chunk owns its funded debit.
func (s *Store) Backfill(ctx context.Context, a queue.Admitting, content string) (BackfillReceipt, error) {
	out := BackfillReceipt{Content: content}
	if err := a.Err(); err != nil {
		return out, err
	}
	err := s.pool.QueryRow(ctx, `WITH r AS (
 SELECT uid,handle,keys,cancelled,COALESCE(purged_count,0) AS purged_count,
 COALESCE(purged_unprojected,false) AS purged_unprojected,
 COALESCE(purged_hold_seconds,0) AS purged_hold_seconds FROM session_external_receipts
 WHERE uid=$1 AND content_id=$2 AND committed ORDER BY epoch DESC LIMIT 1), manifest AS (
 SELECT r.handle,r.keys,r.cancelled,r.purged_count,r.purged_unprojected,r.purged_hold_seconds,
 c.chunk_key,c.state,c.metadata,c.speech_seconds,
 CASE WHEN c.state='silent' THEN 'silence'
 WHEN c.state='complete' AND c.result IS NULL THEN 'no_words'
 WHEN (`+transcribed+`) THEN COALESCE(c.audio_state,'pending') ELSE 'unknown' END AS audio_outcome,
 (`+transcribed+`) AND c.audio_state='saved' AS audio_saved,
 s.deleted_at IS NULL AND (c.state='silent' OR
 (c.state='complete' AND (c.result IS NULL OR (s.flushed>=COALESCE(c.backfill_revision,s.revision) AND s.conversation_id IS NOT NULL)))) AS projected
 FROM r LEFT JOIN session_chunks c ON c.uid=r.uid AND c.chunk_key=ANY(r.keys) AND r.handle=ANY(c.upload_ids)
 LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id)
 SELECT handle,cardinality(keys),cancelled,
 NOT purged_unprojected AND count(chunk_key)+purged_count=cardinality(keys)
 AND COALESCE(bool_and(projected) FILTER(WHERE chunk_key IS NOT NULL),true),
 NOT cancelled AND count(chunk_key)=cardinality(keys) AND bool_and(state='failed'),
 purged_hold_seconds+COALESCE(sum(speech_seconds) FILTER(WHERE projected AND metadata->>'hold_content'=$2),0),
 COALESCE(max(metadata->>'hold_period') FILTER(WHERE metadata->>'hold_content'=$2),''),
 count(chunk_key)+purged_count=cardinality(keys)
 AND COALESCE(bool_and(projected OR state='failed') FILTER(WHERE chunk_key IS NOT NULL),true),
 cardinality(keys)>0 AND count(chunk_key)+purged_count=cardinality(keys)
 AND count(chunk_key) FILTER(WHERE audio_saved)=count(chunk_key),
 purged_count,COALESCE(jsonb_object_agg(chunk_key,audio_outcome) FILTER(WHERE chunk_key IS NOT NULL),'{}'::jsonb)
 FROM manifest r
 GROUP BY r.handle,r.keys,r.cancelled,purged_count,purged_unprojected,purged_hold_seconds`, a.Tenant(), content).Scan(&out.Handle, &out.Segments, &out.Cancelled, &out.Projected, &out.Failed, &out.Seconds, &out.Period, &out.Terminal, &out.RemainingAudioSaved, &out.PurgedCount, &out.AudioParts)
	if errors.Is(err, pgx.ErrNoRows) {
		return out, nil
	}
	out.Found = err == nil
	out.PurgeTerminal = out.Cancelled && out.Terminal
	return out, err
}

func unfundedBackfill(plan *AudioPlan, lane string, chunks []session.Chunk) bool {
	if (plan != nil && (plan.paid() || plan.funded())) || lane != "backfill" {
		return false
	}
	for _, c := range chunks {
		var m session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &m) == nil && (m.JournalGeneration != nil || m.HoldContent != "") {
			return true
		}
	}
	return false
}
