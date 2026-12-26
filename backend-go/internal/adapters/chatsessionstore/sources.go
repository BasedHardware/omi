package chatsessionstore

import (
	"slices"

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
	var ids []string
	links := listItems(row["memories_id"])
	for _, link := range links {
		ids = append(ids, textOr(link, ""))
	}
	memories := listItems(row["memories"])
	for _, item := range memories {
		ids = append(ids, sourceField(item, "id"))
	}
	for _, container := range []map[string]any{row, metadataObject(row["metadata"])} {
		blocks := listItems(container["content_blocks"])
		for _, item := range blocks {
			ids = append(ids, blockSource(item))
		}
	}
	if evidence, ok := row["evidence"].(map[string]any); ok {
		for _, ref := range listItems(evidence["references"]) {
			ids = append(ids, sourceField(ref, "conversation_id"))
		}
	}
	return slices.DeleteFunc(ids, func(id string) bool { return id == "" })
}

func filterSources(tx docstore.TenantReadTx, rows []docstore.ScanRow) error {
	var ids []string
	for _, row := range rows {
		ids = append(ids, sourceIDs(row.Fields)...)
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	markers, err := tx.GetMany("deleted_conversations", ids)
	if err != nil {
		return err
	}
	removed := map[string]bool{}
	for i, marker := range markers {
		if marker.Exists {
			removed[ids[i]] = true
		}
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
