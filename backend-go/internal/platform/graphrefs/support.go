// Package graphrefs verifies graph citations within the caller's owner-scoped read.
package graphrefs

import (
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type getDoc func(...string) (map[string]any, error)

// LiveMemory checks the canonical authority first. The legacy graph renders
// canonical citations separately from their revision-checked assertions.
func LiveMemory(get getDoc, id string, legacyOnly bool) (bool, error) {
	if !docstore.StorableID(id) {
		return false, nil
	}
	item, err := get("memory_items", id)
	if err != nil {
		return false, err
	}
	if item != nil {
		if legacyOnly {
			return false, nil
		}
		if item["status"] == "superseded" {
			next := stringField(item, "superseded_by")
			if !docstore.StorableID(next) {
				return true, nil
			}
			replacement, e := get("memory_items", next)
			return replacement["status"] != "tombstoned", e
		}
		if item["status"] != "active" {
			return item["status"] != "tombstoned", nil
		}
		return item["source_state"] == "active" || item["source_state"] == "missing", nil
	}
	override, err := get("memory_historical_overrides", id)
	if err != nil || override != nil {
		return false, err
	}
	row, err := get("memories", id)
	return row != nil && row["deleted"] != true && row["is_deleted"] != true && row["deleted_at"] == nil &&
		row["hidden"] != true && row["suppressed"] != true &&
		row["pre_pairing_quarantined"] != true && row["home_hidden_reason"] != "pre_account_untrusted_capture" &&
		!slices.Contains([]any{"tombstoned", "deleted", "purged", "superseded"}, row["status"]) &&
		row["source_state"] != "tombstoned" && row["source_state"] != "purged", err
}

const maxCitations = 100

func sourceIDs(raw any) []string {
	values, ok := raw.([]any)
	if !ok {
		return nil
	}
	var ids []string
	seen := map[string]bool{}
	for _, value := range values {
		if id, valid := value.(string); valid && docstore.StorableID(id) && !seen[id] {
			seen[id] = true
			ids = append(ids, id)
			if len(ids) > maxCitations {
				break
			}
		}
	}
	return ids
}

// Supported bounds each check even for callers without a list budget.
func Supported(get getDoc, row map[string]any) (bool, error) {
	return supported(get, row, maxCitations)
}

func supported(get getDoc, row map[string]any, depth int) (bool, error) {
	memories, conversations := sourceIDs(row["memory_ids"]), sourceIDs(row["conversation_ids"])
	if len(memories)+len(conversations) == 0 || len(memories) > maxCitations || len(conversations) > maxCitations {
		return true, nil
	}
	for _, id := range memories[:min(depth, len(memories))] {
		if live, err := LiveMemory(get, id, false); err != nil || live {
			return live, err
		}
	}
	for _, id := range conversations[:min(depth, len(conversations))] {
		if live, err := liveConversation(get, id); err != nil || live {
			return live, err
		}
	}
	return false, nil
}

func liveConversation(get getDoc, id string) (bool, error) {
	if !docstore.StorableID(id) {
		return false, nil
	}
	convo, err := get("conversations", id)
	if err != nil || convo == nil || convo["deleted"] == true || convo["discarded"] == true || convo["is_locked"] == true ||
		convo["pre_pairing_quarantined"] == true || convo["home_hidden_reason"] == "pre_account_untrusted_capture" ||
		convo["status"] == "failed" || convo["recording"] == true {
		return false, err
	}
	marker, err := get("deleted_conversations", id)
	if err != nil || marker != nil {
		return false, err
	}
	if stored, ok := convo["id"].(string); ok && stored != "" && stored != id {
		if strings.Contains(stored, "/") {
			return false, nil
		}
		marker, err = get("deleted_conversations", stored)
	}
	return marker == nil && err == nil, err
}
