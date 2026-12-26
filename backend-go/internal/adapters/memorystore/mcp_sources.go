package memorystore

import "encoding/json"

// memoryConversationIDs mirrors conversation_sources.memory_conversation_ids
// across canonical evidence and older linked-memory records.
func memoryConversationIDs(raw productRow) []string {
	var ids []string
	add := func(value any) {
		if id, ok := value.(string); ok && id != "" {
			ids = append(ids, id)
		}
	}
	evidence := func(row fields) {
		add(row["conversation_id"])
		if row["source_type"] == "conversation" {
			add(row["source_id"])
		}
	}
	each := func(value any, visit func(fields)) {
		list, _ := value.([]any)
		for _, v := range list {
			if row, ok := v.(productRow); ok {
				visit(row)
			}
		}
	}
	row := fields(raw)
	add(row["source_conversation_id"])
	for _, item := range []fields{row, row.object("candidate")} {
		evidence(item)
		for _, key := range []string{"evidence", "evidence_set"} {
			entries := item[key]
			if wrapper := item.object(key); wrapper != nil {
				evidence(wrapper)
				entries = wrapper["references"]
			}
			each(entries, evidence)
		}
	}
	each(row["provenance"], func(r fields) {
		if r["kind"] == "conversation" {
			add(r["id"])
		}
	})
	each(row["memories"], func(r fields) { add(r["id"]) })
	linked, _ := row["memories_id"].([]any)
	for _, id := range linked {
		add(id)
	}
	metadata := row.object("metadata")
	if text, ok := row["metadata"].(string); ok {
		if json.Unmarshal([]byte(text), &metadata) != nil {
			metadata = nil
		}
	}
	for _, container := range []fields{row, metadata} {
		each(container["content_blocks"], func(block fields) {
			switch block["type"] {
			case "itemLink":
				if block["kind"] == "conversation" {
					add(block["id"])
				}
			case "captureLink", "conversationLink":
				add(block["conversation_id"])
			}
		})
	}
	return ids
}
