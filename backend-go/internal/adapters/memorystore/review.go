// Package memorystore reads memory review documents through the owner fence.
package memorystore

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Store reads review details from Firestore.
type Store struct {
	docs *docstore.Store
}

// New constructs the review adapter.
func New(docs *docstore.Store) *Store { return &Store{docs: docs} }

// ReviewDetail returns the caller's review row, or ErrReviewNotFound when absent.
func (s *Store) ReviewDetail(ctx context.Context, call apix.Call, id string) (map[string]any, error) {
	if !docstore.ValidSegment(id) {
		return nil, memories.ErrReviewNotFound
	}
	owner := call.Tenant()
	ref := []string{"memory_review_queue", id}
	var row map[string]any
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		row = nil
		found, getErr := tx.Get(ref, &row)
		if getErr != nil || !found {
			return getErr
		}
		if _, ok := row["review_id"]; !ok {
			row["review_id"] = id
		}
		if row["authority"] == "canonical_memory" {
			return projectReviews(tx, owner, []productRow{row})
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	if row == nil {
		return nil, memories.ErrReviewNotFound
	}
	if _, ok := row["status"]; !ok {
		row["status"] = "pending"
	}
	if !isString(row["review_id"]) || !isString(row["status"]) {
		return nil, errors.New("invalid review response")
	}
	_, err = reviewValue(row)
	if err != nil {
		return nil, err
	}
	return row, nil
}

func projectReviews(tx docstore.TenantReadTx, owner string, rows []productRow) error {
	var ids []string
	for _, row := range rows {
		if row["authority"] == "canonical_memory" && (row["status"] == "pending" || row["status"] == "pending_review") {
			if id := reviewID(row["fact_id"]); docstore.ValidSegment(id) {
				ids = append(ids, id)
			}
		}
	}
	docs, err := tx.GetMany("memory_items", ids)
	if err != nil {
		return err
	}
	sources := make(map[string]docstore.Snapshot, len(ids))
	for i, id := range ids {
		sources[id] = docs[i]
	}
	for _, row := range rows {
		if row["authority"] != "canonical_memory" {
			continue
		}
		id := reviewID(row["fact_id"])
		reason := reviewSourceReason(sources[id], owner, id, row)
		if reason == "" {
			continue
		}
		redacted := productRow{}
		if identity := firstNonempty(id, reviewID(fields(row).object("candidate")["id"])); identity != "" {
			redacted["id"] = identity
		}
		row["candidate"], row["permitted_uses"] = redacted, []string{}
		if reason != "closed" {
			row["status"] = "tombstoned"
			row["reason"] = "canonical_review_" + reason
		}
	}
	return nil
}

func reviewSourceReason(doc docstore.Snapshot, owner, id string, row productRow) string {
	if row["status"] != "pending" && row["status"] != "pending_review" {
		return "closed"
	}
	if !docstore.ValidSegment(id) {
		return "identity_missing"
	}
	if !doc.Exists {
		return "source_missing"
	}
	source, valid := decodeReviewSource(doc.Fields)
	if !valid || source.owner != owner || source.id != id {
		return "source_invalid"
	}
	revision, ok := integer(row["source_item_revision"])
	ok = ok && !isString(row["source_item_revision"])
	if !source.active || source.route != "review" || !equalString(source.commit, row["source_commit_id"]) ||
		!ok || source.revision != revision || !equalString(source.hash, row["source_content_hash"]) {
		return "source_stale"
	}
	return ""
}

// Python applies str(value or "").strip() to both IDs. Firestore
// returns persisted integers as int64, with zero falling back to the next ID.
func reviewID(value any) string {
	switch v := value.(type) {
	case nil:
		return ""
	case int64:
		if v == 0 {
			return ""
		}
	case float64:
		if v == 0 {
			return ""
		}
	case bool:
		if !v {
			return ""
		}
	case []any:
		if len(v) == 0 {
			return ""
		}
	case map[string]any:
		if len(v) == 0 {
			return ""
		}
	}
	return strings.TrimSpace(memories.PythonText(value))
}

func firstNonempty(first, second string) string {
	if first != "" {
		return first
	}
	return second
}

func equalString(value *string, other any) bool {
	if value == nil {
		return other == nil
	}
	text, ok := other.(string)
	return ok && *value == text
}
