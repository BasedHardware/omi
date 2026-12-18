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
	Content        string   `json:"content_id"`
	Cancelled      bool     `json:"cancelled"`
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
 SELECT uid,handle,keys,cancelled FROM session_external_receipts
 WHERE uid=$1 AND content_id=$2 AND committed ORDER BY epoch DESC LIMIT 1), manifest AS (
 SELECT r.handle,r.keys,r.cancelled,c.chunk_key,c.state,c.metadata,c.speech_seconds,
 s.deleted_at IS NULL AND (c.state='silent' OR
 (c.state='complete' AND (c.result IS NULL OR (s.flushed=s.revision AND s.conversation_id IS NOT NULL)))) AS projected
 FROM r LEFT JOIN session_chunks c ON c.uid=r.uid AND c.chunk_key=ANY(r.keys) AND r.handle=ANY(c.upload_ids)
 LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id)
 SELECT handle,cardinality(keys),cancelled, NOT cancelled AND count(chunk_key)=cardinality(keys) AND bool_and(projected),
 count(chunk_key)=cardinality(keys) AND bool_and(state='failed'),
 COALESCE(sum(speech_seconds) FILTER(WHERE metadata->>'hold_content'=$2),0),
 COALESCE(max(metadata->>'hold_period') FILTER(WHERE metadata->>'hold_content'=$2),''),
 CASE WHEN NOT cancelled AND count(chunk_key)=cardinality(keys) AND bool_and(projected OR state='failed')
 THEN COALESCE(sum(speech_seconds) FILTER(WHERE projected AND metadata->>'journal_content'=$2),0) END
 FROM manifest r
 GROUP BY r.handle,r.keys,r.cancelled`, a.Tenant(), content).Scan(&out.Handle, &out.Segments, &out.Cancelled, &out.Projected, &out.Failed, &out.Seconds, &out.Period, &out.JournalSeconds)
	if errors.Is(err, pgx.ErrNoRows) {
		return out, nil
	}
	out.Found = err == nil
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
	if (plan != nil && plan.paid()) || lane != "backfill" {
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
