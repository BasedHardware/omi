package devtailstore

import (
	"context"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// Search rechecks the grant and owner after the external lookup. Never trust
// an index to report current visibility, deletion or lock state.
func (s *Store) Search(ctx context.Context, c apix.Call, q devtail.Search) (devtail.Document, error) {
	if err := s.check(ctx, c, !q.Conversations, false); err != nil {
		return nil, err
	}
	results, err := s.Index.Search(ctx, c, c.Operation("search"), q)
	if err != nil {
		return nil, devtail.Refuse(503, "Search temporarily unavailable")
	}
	rows := []doc{}
	now := s.Clock.Now().UTC()
	principal := c.Principal()
	err = s.Docs.FencedRead(ctx, c, principal.Tenant, func(tx *docstore.Tx) error {
		if !q.Conversations {
			if e := authorize(tx, principal, false); e != nil {
				return e
			}
		}
		rows = rows[:0]
		seen := map[string]bool{}
		for _, hit := range results.Hits[:min(len(results.Hits), q.Limit)] {
			if seen[hit.ID] {
				continue
			}
			seen[hit.ID] = true
			d, e := loadHit(tx, principal.Tenant, hit, q, now)
			if e != nil {
				return e
			}
			if len(d) > 0 {
				rows = append(rows, d)
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return envelope(q, results, rows), nil
}

func loadHit(tx *docstore.Tx, uid string, h Hit, q devtail.Search, now time.Time) (doc, error) {
	kind := "memories"
	if q.Conversations {
		kind = "conversations"
	}
	ref, err := rowRef(uid, kind, h.ID)
	if err != nil {
		return nil, err
	}
	var d doc
	found, err := tx.Get(ref, &d)
	if err != nil {
		return nil, err
	}
	if !found || d["deleted"] == true || d["is_locked"] == true || playback.Quarantined(d) {
		return doc{}, nil
	}
	if q.Conversations {
		if playback.Withdrawn(d) {
			return doc{}, nil
		}
		return card(tx, uid, h.ID, d, q)
	}
	if !eligible(d) || d["uid"] != uid || d["memory_id"] != h.ID || text(d["content"]) == "" {
		return doc{}, nil
	}
	if expires, ok := d["expires_at"].(time.Time); ok && !expires.After(now) {
		return doc{}, nil
	}
	out := doc{"id": h.ID, "content": d["content"], "category": nested(d, "promotion")["category"], "relevance_score": math.RoundToEven(h.Score*1e4) / 1e4}
	if out["category"] == nil {
		out["category"] = "interesting"
	}
	if !q.Vector {
		out["source_at"], out["extracted_at"] = earliest(d, "captured_at"), earliest(d, "extracted_at")
		out["capture_confidence"], out["veracity"] = d["capture_confidence"], d["veracity"]
	}
	return out, nil
}

func earliest(d doc, key string) any {
	var first *time.Time
	if rows, ok := d["evidence"].([]any); ok {
		for _, v := range rows {
			row, valid := v.(doc)
			if !valid {
				continue
			}
			if t, dated := row[key].(time.Time); dated && (first == nil || t.Before(*first)) {
				first = &t
			}
		}
	}
	return first
}

func card(tx *docstore.Tx, uid, id string, d doc, q devtail.Search) (devtail.Document, error) {
	tomb, err := rowRef(uid, "deleted_conversations", id)
	if err != nil {
		return nil, err
	}
	var marker doc
	gone, err := tx.Get(tomb, &marker)
	if err != nil {
		return nil, err
	}
	date, ok := d["created_at"].(time.Time)
	if gone || d["discarded"] == true || !ok || q.Start != nil && date.Before(*q.Start) || q.End != nil && date.After(*q.End) {
		return doc{}, nil
	}
	out := project(d, "created_at started_at finished_at updated_at language arrival_at")
	out["id"], out["structured"], out["discarded"] = id, summary(d, false), false
	out["participants_included"], out["participants"], out["person_ids"] = true, []any{}, []string{}
	return out, nil
}

func envelope(q devtail.Search, r Results, rows []doc) doc {
	if q.Conversations {
		coverage := "none"
		switch {
		case r.Vectors && r.Keyword:
			coverage = "summary_vectors_and_keyword"
		case r.Keyword:
			coverage = "keyword_only"
		case r.Vectors:
			coverage = "summary_vectors_only"
		}
		out := doc{"conversations": rows, "search_coverage": coverage, "message": nil}
		if len(rows) == 0 {
			out["message"] = "Unindexed content may still match; browse a date window."
		}
		return out
	}
	out := doc{"effective_limit": q.Limit, "search_coverage": "eligible_indexed_memories"}
	if !q.Vector {
		out["memories"] = rows
		if len(rows) == 0 {
			out["message"] = "No eligible indexed matches. This does not establish absence; use the memory list."
		}
		return out
	}
	out["items"], out["returned_count"], out["archive_default_visible"], out["message"] = rows, len(rows), false, nil
	out["policy"] = doc{"consumer": "developer_api", "app_has_default_memory_grant": true, "archive_capability": false, "raw_provenance_capability": false}
	if len(rows) == 0 {
		out["message"] = "No eligible indexed matches; use the memory list to inspect unindexed content."
	}
	return out
}
