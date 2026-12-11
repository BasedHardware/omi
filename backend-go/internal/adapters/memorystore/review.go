// Package memorystore reads memory review documents through the owner fence.
package memorystore

import (
	"context"
	"errors"
	"strconv"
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
	if !validDocumentID(id) {
		return nil, memories.ErrReviewNotFound
	}
	owner := call.Tenant()
	ref, err := docstore.Doc("users", owner, "memory_review_queue", id)
	if err != nil {
		return nil, err
	}
	var row map[string]any
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		row = nil
		found, getErr := tx.Get(ref, &row)
		if getErr != nil || !found {
			return getErr
		}
		if _, ok := row["review_id"]; !ok {
			row["review_id"] = id
		}
		if row["authority"] == "canonical_memory" {
			return projectReview(tx, owner, row)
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

func projectReview(tx *docstore.Tx, owner string, row map[string]any) error {
	f := fields(row)
	memoryID := reviewID(f["fact_id"])
	candidateID := reviewID(f.object("candidate")["id"])
	reason, err := reviewSourceReason(tx, owner, memoryID, row)
	if err != nil || reason == "" {
		return err
	}
	redacted := map[string]any{}
	if id := firstNonempty(memoryID, candidateID); id != "" {
		redacted["id"] = id
	}
	row["candidate"], row["permitted_uses"] = redacted, []string{}
	if reason != "closed" {
		row["status"] = "tombstoned"
		row["reason"] = "canonical_review_" + reason
	}
	return nil
}

func reviewSourceReason(tx *docstore.Tx, owner, id string, row map[string]any) (string, error) {
	if row["status"] != "pending" && row["status"] != "pending_review" {
		return "closed", nil
	}
	if !validDocumentID(id) {
		return "identity_missing", nil
	}
	ref, err := docstore.Doc("users", owner, "memory_items", id)
	if err != nil {
		return "", err
	}
	var fields map[string]any
	found, err := tx.Get(ref, &fields)
	if err != nil {
		return "", err
	}
	if !found {
		return "source_missing", nil
	}
	source, valid := decodeReviewSource(fields)
	if !valid || source.owner != owner || source.id != id {
		return "source_invalid", nil
	}
	revision, ok := integer(row["source_item_revision"])
	ok = ok && !isString(row["source_item_revision"])
	if !source.active || source.route != "review" || !equalString(source.commit, row["source_commit_id"]) ||
		!ok || source.revision != revision || !equalString(source.hash, row["source_content_hash"]) {
		return "source_stale", nil
	}
	return "", nil
}

// Python applies str(value or "").strip() to both IDs. Firestore
// returns persisted integers as int64, with zero falling back to the next ID.
func reviewID(value any) string {
	switch v := value.(type) {
	case string:
		return strings.TrimSpace(v)
	case int64:
		if v != 0 {
			return strconv.FormatInt(v, 10)
		}
	}
	return ""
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

func validDocumentID(id string) bool {
	return id != "" && id != "." && id != ".." && !strings.Contains(id, "/")
}
