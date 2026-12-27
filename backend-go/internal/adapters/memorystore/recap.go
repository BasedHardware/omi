package memorystore

import (
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// RecapLearning uses the same suppression checks, decryption and validation
// as historical reads. Only a verified rejection or retirement removes a card.
func (s *Product) RecapLearning(tx docstore.TenantReadTx, owner, id string, raw map[string]any) (map[string]any, bool) {
	if raw["id"] != id || raw["is_locked"] == true {
		return nil, false
	}
	excluded, err := historicalExclusions(tx, &s.Codec, owner, []string{id})
	if err != nil || excluded[id] {
		return nil, false
	}
	w := &listWalk{uid: owner, q: memories.ListQuery{Scope: "all"}}
	row, links := s.readLegacy(w, memoryPoint{ID: id}, raw)
	if row == nil {
		return nil, false
	}
	if !liveSources(tx, links) {
		return nil, false
	}
	if raw["invalid_at"] != nil || raw["user_review"] == false || raw["source_state"] == "tombstoned" || raw["source_state"] == "purged" {
		return nil, true
	}
	content, hasContent := row["content"].(string)
	captured := pyvalue.DateTime(raw["created_at"])
	if !hasContent || strings.TrimSpace(content) == "" || captured == "" {
		return nil, false
	}
	return map[string]any{"memory_id": id, "content": content, "category": row["category"], "captured_at": captured}, true
}

func liveSources(tx docstore.TenantReadTx, links []string) bool {
	// MemoryService.fetch also calls visible_records without a list budget.
	slices.Sort(links)
	links = slices.Compact(links)
	if len(links) >= 10 {
		probe, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"__name__"}, Limit: 1})
		if err != nil || len(probe) == 0 {
			return err == nil
		}
	}
	removed, err := tx.DeletedConversations(links)
	return err == nil && !slices.ContainsFunc(links, func(id string) bool { return removed[id] })
}
