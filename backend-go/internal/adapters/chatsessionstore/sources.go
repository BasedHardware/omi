package chatsessionstore

import (
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func sourceField(item any, key string) string {
	switch v := item.(type) {
	case *pyObject:
		return textOr(v.get(key), "")
	case map[string]any:
		return textOr(v[key], "")
	}
	return ""
}

func blockSource(item any) string {
	switch sourceField(item, "type") {
	case "itemLink":
		if sourceField(item, "kind") == "conversation" {
			return sourceField(item, "id")
		}
	case "conversationLink", "captureLink":
		return sourceField(item, "conversation_id")
	}
	return ""
}

func sourceIDs(row map[string]any) []string {
	ids := map[string]bool{}
	addEvidence(ids, row)
	ids[textOr(row["source_conversation_id"], "")] = true
	for _, source := range listItems(row["provenance"]) {
		if sourceField(source, "kind") == "conversation" {
			ids[sourceField(source, "id")] = true
		}
	}
	for _, link := range listItems(row["memories_id"]) {
		ids[textOr(link, "")] = true
	}
	for _, item := range listItems(row["memories"]) {
		ids[sourceField(item, "id")] = true
	}
	for _, container := range []map[string]any{row, metadataObject(row["metadata"])} {
		for _, item := range listItems(container["content_blocks"]) {
			ids[blockSource(item)] = true
		}
	}
	delete(ids, "")
	return slices.Sorted(maps.Keys(ids))
}

// Python rejects a path in place of a conversation ID before any marker
// lookup, even when the marker collection is empty.
func validateSourceIDs(ids []string) error {
	for _, id := range ids {
		if strings.Contains(id, "/") {
			return &apix.Error{Status: 503, Reason: chatsessions.StoreFailed, Detail: "Conversation temporarily unavailable", Header: map[string]string{"Retry-After": "2"}}
		}
	}
	return nil
}

func filterSources(tx docstore.TenantReadTx, rows []docstore.ScanRow) error {
	var ids []string
	for _, row := range rows {
		normalizeLinks(row.Fields)
		ids = append(ids, sourceIDs(row.Fields)...)
	}
	if err := validateSourceIDs(ids); err != nil {
		return err
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	removed, err := deletedSources(tx, ids)
	if err != nil {
		return err
	}
	if len(removed) > 0 {
		for _, row := range rows {
			pruneSources(row.Fields, removed)
		}
	}
	return nil
}

func pruneSources(fields map[string]any, removed map[string]bool) {
	if ids, ok := fields["memories_id"].([]any); ok {
		fields["memories_id"] = slices.DeleteFunc(ids, func(item any) bool { return removed[textOr(item, "")] })
	}
	if memories, ok := fields["memories"].([]any); ok {
		fields["memories"] = slices.DeleteFunc(memories, func(item any) bool { return removed[sourceField(item, "id")] })
	}
	if evidence, ok := fields["evidence"].(map[string]any); ok {
		if refs, ok := evidence["references"].([]any); ok {
			evidence["references"] = slices.DeleteFunc(refs, func(item any) bool { return removed[sourceField(item, "conversation_id")] })
		}
	}
	gone := func(item any) bool { return removed[blockSource(item)] }
	if blocks, ok := fields["content_blocks"].([]any); ok {
		fields["content_blocks"] = slices.DeleteFunc(blocks, gone)
	}
	raw, _ := parsePyJSON(textOr(fields["metadata"], ""))
	if meta, ok := raw.(*pyObject); ok {
		blocks := listItems(meta.get("content_blocks"))
		if kept := slices.DeleteFunc(blocks, gone); len(kept) != len(blocks) {
			meta.set("content_blocks", kept)
			fields["metadata"] = dumpPyJSON(meta)
		}
	}
}

func listItems(value any) []any {
	if items, ok := value.([]any); ok {
		return items
	}
	return nil
}

// Python probes the collection before billing point misses on a large page.
func deletedSources(tx docstore.TenantReadTx, ids []string) (map[string]bool, error) {
	if len(ids) >= 10 {
		rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "deleted_conversations", Fields: []string{"id"}, Limit: 1})
		if err != nil || len(rows) == 0 {
			return nil, err
		}
	}
	markers, err := tx.DeletedConversations(ids)
	if err != nil {
		return nil, err
	}
	for id, gone := range markers {
		if !gone {
			delete(markers, id)
		}
	}
	return markers, nil
}

func normalizeLinks(fields map[string]any) {
	if value, ok := fields["memories_id"]; ok && value == nil {
		fields["memories_id"] = []any{}
	}
}
