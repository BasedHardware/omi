package chatsessionstore

import (
	"maps"
	"regexp"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Tool output may be truncated mid-JSON. These IDs can also name non-conversations.
var toolIDs = regexp.MustCompile(`(?i)(?:source|conversation)_?ids?[\\"\s:\[]+([^\\"/\s,\]}]+)|\b([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b`)

func checkSharedSources(tx docstore.TenantReadTx, row map[string]any) error {
	pending := publicSources(row)
	seen := map[string]bool{}
	for len(pending) > 0 {
		ids := slices.Sorted(maps.Keys(pending))
		markers, err := tx.GetMany("deleted_conversations", ids)
		if err != nil {
			return err
		}
		for _, marker := range markers {
			if marker.Exists {
				return shareMissing()
			}
		}
		docs, err := tx.GetMany("conversations", ids)
		if err != nil {
			return err
		}
		pending, err = mergedSources(ids, docs, pending, seen)
		if err != nil {
			return err
		}
	}
	return nil
}
func mergedSources(ids []string, docs []docstore.Snapshot, pending, seen map[string]bool) (map[string]bool, error) {
	next := map[string]bool{}
	for i, doc := range docs {
		seen[ids[i]] = true
		if target := doc.Fields["sync_merged_into"]; pyvalue.WithNumber(target) {
			id, ok := target.(string)
			if !ok {
				return nil, docstore.ErrPath
			}
			next[id] = true
		} else if pyvalue.WithNumber(doc.Fields["deleted"]) || (!doc.Exists && pending[ids[i]]) {
			return nil, shareMissing()
		}
	}
	for id := range next {
		if seen[id] {
			delete(next, id)
		}
	}
	return next, nil
}

func publicSources(row map[string]any) map[string]bool {
	ids := map[string]bool{}
	for _, id := range sourceIDs(row) {
		ids[id] = true
	}
	ids[textOr(row["source_conversation_id"], "")] = true
	for _, p := range listItems(row["provenance"]) {
		if sourceField(p, "kind") == "conversation" {
			ids[sourceField(p, "id")] = true
		}
	}
	addEvidence(ids, row)
	addPublicLinks(ids, row)
	for id := range ids {
		if id == "" || id == "." || id == ".." || len(id) > 1500 || strings.Contains(id, "/") || (len(id) >= 4 && strings.HasPrefix(id, "__") && strings.HasSuffix(id, "__")) {
			delete(ids, id)
		}
	}
	return ids
}

func addEvidence(ids map[string]bool, row map[string]any) {
	evidence := func(item any) {
		ids[sourceField(item, "conversation_id")] = true
		if sourceField(item, "source_type") == "conversation" {
			ids[sourceField(item, "source_id")] = true
		}
	}
	candidate := metadataObject(row["candidate"])
	for _, item := range []map[string]any{row, candidate} {
		evidence(item)
		for _, key := range []string{"evidence", "evidence_set"} {
			entries := item[key]
			if obj, ok := entries.(map[string]any); ok {
				evidence(obj)
				entries = obj["references"]
			}
			for _, ref := range listItems(entries) {
				evidence(ref)
			}
		}
	}
}
func addPublicLinks(ids map[string]bool, row map[string]any) {
	meta := metadataObject(row["metadata"])
	for _, container := range []map[string]any{row, meta} {
		for _, item := range listItems(container["content_blocks"]) {
			addBlockLinks(ids, item)
		}
	}
	envelope := metadataObject(meta["evidence"])
	for _, refs := range []any{meta["resources"], envelope["references"]} {
		for _, ref := range listItems(refs) {
			ids[sourceField(ref, "conversationId")] = true
			if sourceField(ref, "referenceKind") == "conversation" {
				ids[sourceField(ref, "sourceID")] = true
			}
		}
	}
}
func addBlockLinks(ids map[string]bool, item any) {
	block := metadataObject(item)
	ids[sourceField(block, "conversationId")] = true
	if block["type"] == "citation" && block["kind"] == "conversation" {
		ids[sourceField(block, "sourceId")] = true
	}
	if sourceField(block["subject"], "kind") == "capture" {
		ids[sourceField(block["subject"], "id")] = true
	}
	if block["targetKind"] == "conversation" {
		ids[sourceField(block, "targetId")] = true
	}
	if block["type"] == "toolCall" {
		for _, key := range []string{"inputDetails", "output"} {
			for _, match := range toolIDs.FindAllStringSubmatch(sourceField(block, key), -1) {
				id := match[1] + match[2]
				if _, ok := ids[id]; !ok {
					ids[id] = false
				}
			}
		}
	}
}
