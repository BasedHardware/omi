package usercontentstore

import (
	"context"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// As in utils/memory/recap_review.py, only the first three cards are
// interactive. Unknown results leave the recorded card unchanged.
func applyLearning(rows []record, results map[string]record) {
	for _, row := range rows {
		refs, valid := row["memories_learned"].([]record)
		if !valid || len(refs) == 0 {
			continue
		}
		kept := make([]record, 0, len(refs))
		used := map[any]bool{}
		for _, ref := range refs[:min(len(refs), 3)] {
			id, validID := ref["memory_id"].(string)
			if !validID {
				continue
			}
			live, known := results[id]
			if !known {
				kept = append(kept, ref)
				continue
			}
			if live != nil && !used[live["memory_id"]] {
				kept = append(kept, live)
				used[live["memory_id"]] = true
			}
		}
		kept = append(kept, refs[min(len(refs), 3):]...)
		row["memories_learned"] = kept
		adjustLearnedCount(row, len(refs)-len(kept))
	}
}

func adjustLearnedCount(row record, removed int) {
	if removed == 0 {
		return
	}
	if count, ok := row["memories_learned_count"].(int64); ok {
		row["memories_learned_count"] = max(0, count-int64(removed))
	}
	if stats, ok := row["stats"].(record); ok {
		adjustLearnedCount(stats, removed)
	}
}

// A unique successor can replace a card. Retirement without a successor
// removes it. Missing data alone is inconclusive.
func (s *Store) resolveLearning(ctx context.Context, tx docstore.TenantReadTx, canonicalRows map[string]record, owner, id string) (record, bool) {
	retired := false
	seen := map[string]bool{}
	for hop := 0; hop < 12 && ctx.Err() == nil; hop++ {
		if seen[id] {
			return nil, retired
		}
		seen[id] = true
		raw, collection, valid := learningItem(tx, canonicalRows, owner, id)
		if !valid {
			return nil, false
		}
		retired = retired || retiredStatus(raw["status"])
		next, unique := learningSuccessor(raw, id)
		if !unique {
			return nil, retired
		}
		if next != "" {
			id = next
			continue
		}
		if collection == "memory_items" && raw["status"] == "active" {
			return activeLearning(raw, id)
		}
		if item, known := s.historicalLearning(tx, collection, owner, id, raw); known {
			return item, true
		}
		target, removed := replacement(tx, owner, id)
		retired = retired || removed
		if target == "" {
			return nil, retired
		}
		id = target
	}
	return nil, false
}

func retiredStatus(status any) bool {
	return status == "hidden" || status == "tombstoned" || status == "superseded"
}

func (s *Store) historicalLearning(tx docstore.TenantReadTx, collection, owner, id string, raw record) (record, bool) {
	if collection != "memories" || s.LegacyLearning == nil {
		return nil, false
	}
	return s.LegacyLearning(tx, owner, id, raw)
}

func learningItem(tx docstore.TenantReadTx, canonicalRows map[string]record, owner, id string) (record, string, bool) {
	if !docstore.StorableID(id) || id != strings.TrimSpace(id) {
		return nil, "", false
	}
	for _, collection := range []string{"memory_items", "memories", "memory_historical_overrides"} {
		raw, cached := canonicalRows[id]
		if collection != "memory_items" || !cached {
			raw = nil
			found, err := tx.Get([]string{collection, id}, &raw)
			if err != nil {
				return nil, "", false
			}
			if !found {
				continue
			}
		}
		if raw != nil {
			return raw, collection, learningIdentity(raw, owner, id, collection == "memory_items")
		}
	}
	return nil, "", true
}

func learningIdentity(raw record, owner, id string, canonical bool) bool {
	uid, hasUID := raw["uid"]
	mid, hasID := raw["memory_id"]
	if !hasID && !canonical {
		mid, hasID = raw["id"]
	}
	return (!canonical && !hasUID || uid == owner) && (!canonical && !hasID || mid == id)
}

func learningSuccessor(row record, id string) (string, bool) {
	var target string
	for _, field := range []string{"canonical_memory_id", "superseded_by", "merged_into", "replaced_by", "replacement_memory_id"} {
		if !pyvalue.Truthy(row[field]) || row[field] == id {
			continue
		}
		next, ok := row[field].(string)
		if !ok || !docstore.StorableID(next) || next != strings.TrimSpace(next) || target != "" && target != next {
			return "", false
		}
		target = next
	}
	return target, true
}

func replacement(tx docstore.TenantReadTx, owner, id string) (string, bool) {
	receipts, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "memory_source_replacements", Fields: []string{"uid", "committed_memory_ids"}, Filters: []docstore.Filter{{Field: "retracted_memory_ids", Operator: "array-contains", Value: id}}, Limit: 2})
	if err != nil || len(receipts) != 1 || receipts[0].Fields["uid"] != owner {
		return "", false
	}
	ids, ok := receipts[0].Fields["committed_memory_ids"].([]any)
	if !ok {
		return "", false
	}
	if len(ids) != 1 {
		return "", true
	}
	next, valid := ids[0].(string)
	if !valid || !docstore.StorableID(next) || strings.TrimSpace(next) != next {
		return "", true
	}
	return next, true
}

func validLearning(raw record, captured time.Time) bool {
	for key := range strings.FieldsSeq("version processing_state visibility user_asserted sensitivity_labels source_state") {
		if raw[key] == nil {
			return false
		}
	}
	updated, ok := pyvalue.AwareTimestamp(raw["updated_at"])
	if !ok || updated.Before(captured) {
		return false
	}
	switch raw["tier"] {
	case "long_term":
		return pyvalue.Truthy(raw["ledger_commit_id"]) && raw["ledger_sequence"] != nil && raw["processing_state"] == "processed"
	case "short_term":
		expires, valid := pyvalue.AwareTimestamp(raw["expires_at"])
		return valid && expires.After(captured)
	case "archive":
		return true
	}
	return false
}

func activeLearning(raw record, id string) (record, bool) {
	text, hasText := raw["content"].(string)
	captured, ok := pyvalue.AwareTimestamp(raw["captured_at"])
	if !ok || !hasText || !validLearning(raw, captured) {
		return nil, false
	}
	promotion, valid := raw["promotion"].(record)
	if !valid && raw["promotion"] != nil {
		return nil, false
	}
	if raw["valid_to"] != nil || promotion["user_review"] == false || raw["source_state"] == "tombstoned" || raw["source_state"] == "purged" {
		return nil, true
	}
	if pyvalue.Truthy(promotion["is_locked"]) || strings.TrimSpace(text) == "" {
		return nil, false
	}
	category, hasCategory := promotion["category"].(string)
	if !hasCategory || !slices.Contains(strings.Fields("interesting system manual workflow core hobbies lifestyle interests habits work skills learnings other auto"), category) {
		category = "interesting"
	}
	return record{"memory_id": id, "content": text, "category": category, "captured_at": pyvalue.DateTime(captured)}, true
}
