package sessionstore

import (
	"context"
	"encoding/json"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// BackfillReceipt binds the original server-held obligation to its committed upload.
type BackfillReceipt struct {
	Content       string `json:"content_id"`
	Cancelled     bool   `json:"cancelled"`
	Terminal      bool   `json:"terminal,omitempty"`
	PurgeTerminal bool   `json:"purge_terminal,omitempty"`
	// Released means that the owner deleted every part without published words, and at least one part.
	// A surviving part with speech and no words still needs the original, so it is not released.
	// The field is always present, so a reader can tell an older worker.
	Released bool `json:"released"`
	// ReleasedBy names the deleted conversations, when all of them are known.
	ReleasedBy     []string `json:"released_by,omitempty"`
	Found          bool     `json:"found"`
	Handle         string   `json:"job_id"`
	Segments       int      `json:"segments"`
	Projected      bool     `json:"projected"`
	Failed         bool     `json:"failed"`
	Seconds        float64  `json:"seconds"`
	JournalSeconds *float64 `json:"journal_seconds,omitempty"`
	Period         string   `json:"period"`
}

// Backfill reads all keys in the original manifest, including silent and failed
// chunks. Only the work that first inserted a chunk owns its funded debit.
func (s *Store) Backfill(ctx context.Context, a queue.Admitting, content string) (BackfillReceipt, error) {
	out := BackfillReceipt{Content: content}
	if err := a.Err(); err != nil {
		return out, err
	}
	err := s.pool.QueryRow(ctx, `WITH r AS (
 SELECT uid,handle,keys,cancelled,COALESCE(purged_count,0) AS purged_count,
 COALESCE(purged_unprojected,false) AS purged_unprojected,purged_conversations,
 COALESCE(purged_hold_seconds,0) AS purged_hold_seconds,
 COALESCE(purged_journal_seconds,0) AS purged_journal_seconds FROM session_external_receipts
 WHERE uid=$1 AND content_id=$2 AND committed ORDER BY epoch DESC LIMIT 1), manifest AS (
 SELECT r.handle,r.keys,r.cancelled,r.purged_count,r.purged_unprojected,r.purged_hold_seconds,r.purged_journal_seconds,r.purged_conversations,
 c.chunk_key,c.state,c.metadata,c.speech_seconds,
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
 CASE WHEN count(chunk_key)+purged_count=cardinality(keys)
 AND COALESCE(bool_and(projected OR state='failed') FILTER(WHERE chunk_key IS NOT NULL),true)
 THEN purged_journal_seconds+COALESCE(sum(speech_seconds) FILTER(WHERE projected AND metadata->>'journal_content'=$2),0) END,
 cancelled AND count(chunk_key)+purged_count=cardinality(keys)
 AND COALESCE(bool_and(projected AND metadata->'speech_detected_no_text' IS DISTINCT FROM 'true'::jsonb)
 FILTER(WHERE chunk_key IS NOT NULL),true),
 CASE WHEN jsonb_array_length(purged_conversations)=purged_count THEN ARRAY(SELECT DISTINCT jsonb_array_elements_text(purged_conversations)) END
 FROM manifest r
 GROUP BY r.handle,r.keys,r.cancelled,purged_count,purged_unprojected,purged_hold_seconds,purged_journal_seconds,purged_conversations`, a.Tenant(), content).Scan(&out.Handle, &out.Segments, &out.Cancelled, &out.Projected, &out.Failed, &out.Seconds, &out.Period, &out.JournalSeconds, &out.Released, &out.ReleasedBy)
	if errors.Is(err, pgx.ErrNoRows) {
		return out, nil
	}
	out.Found = err == nil
	// The CASE yields a non-null sum (including zero) only once every
	// original key is accounted for and no survivor still awaits projection.
	out.Terminal = out.JournalSeconds != nil
	out.PurgeTerminal = out.Cancelled && out.Terminal
	if !out.Released {
		out.ReleasedBy = nil
	}
	return out, err
}

// CheckJournal enrolls the production journal root in the same transaction
// as the conversation write. Generation zero is a real generation.
func CheckJournal(tx *docstore.Tx, uid string, generation int64) error {
	ref, err := docstore.Doc("pendant_journal_prod", session.OwnerKey(uid))
	if err != nil {
		return err
	}
	var root map[string]any
	found, err := tx.Get(ref, &root)
	if err != nil {
		return err
	}
	if !found || root["state"] != "open" || root["generation"] != generation {
		return session.ErrDeleted
	}
	return nil
}

// JournalOpen checks the independent revocation fence before artifact access.
func (s *Store) JournalOpen(ctx context.Context, a queue.Admitting, generation *int64) error {
	if generation == nil {
		return nil
	}
	if s.Plans == nil || s.Plans.Docs == nil {
		return session.ErrInvalid
	}
	uid := a.Tenant()
	return s.Plans.Docs.FencedRead(ctx, a, uid, func(tx *docstore.Tx) error {
		return CheckJournal(tx, uid, *generation)
	})
}

// CheckClaim runs before staging. Only a live worker claim may submit the
// original dispatch id; a generation alone cannot prove ownership.
func (s *Store) CheckClaim(ctx context.Context, a queue.Admitting, generation int64, content, token string, until float64) error {
	if s.Plans == nil || s.Plans.Docs == nil {
		return session.ErrInvalid
	}
	uid := a.Tenant()
	return s.Plans.Docs.FencedRead(ctx, a, uid, func(tx *docstore.Tx) error {
		if err := CheckJournal(tx, uid, generation); err != nil {
			return err
		}
		ref, err := docstore.Doc("pendant_journal_prod", session.OwnerKey(uid), "pendant_journal_work", content)
		if err != nil {
			return err
		}
		var work map[string]any
		found, err := tx.Get(ref, &work)
		if err != nil {
			return err
		}
		expiry, ok := work["until"].(float64)
		if !ok || !found || work["id"] != content || work["state"] != "claimed" || work["token"] != token || expiry <= until {
			return session.ErrLease
		}
		return nil
	})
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
