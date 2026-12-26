package main

import (
	"fmt"
	"testing"
	"time"
)

func TestMCPRPCMemoryConversationSources(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	evidence := func(kind, id string) rpcDoc {
		return rpcDoc{"evidence_id": "ev-" + id, "source_type": kind, "source_id": id, "source_version": "1", "artifact_preservation": "preserved"}
	}
	memory := func(i int, id, content string, refs ...rpcDoc) {
		f.write(root+"memory_items/"+id, rpcDoc{
			"memory_id": id, "uid": f.uid, "visibility": "private", "version": 1, "tier": "short_term", "status": "active",
			"processing_state": "processed", "content": content, "source_state": "active", "user_asserted": true,
			"sensitivity_labels": []string{}, "captured_at": now.Add(-time.Hour), "updated_at": now.Add(-time.Duration(i) * time.Second),
			"expires_at": now.Add(time.Hour), "evidence": refs,
		})
	}
	hidden := evidence("chat", "message")
	hidden["conversation_id"], hidden["provenance_visibility"] = "removed", "hidden"
	memory(0, "m1", "flight from source", evidence("conversation", "removed"))
	memory(1, "gone", "flight from mixed", evidence("conversation", "live"), hidden)
	memory(2, "locked", "flight unrelated", evidence("manual", "removed"))
	memory(3, "other", "flight other owner", evidence("conversation", "foreign"))
	memory(4, "invalid", "flight invalid", evidence("conversation", "a/b"))
	memory(5, "edit", "flight detached", rpcDoc{"evidence_id": "scrubbed", "source_type": "conversation",
		"source_id": nil, "conversation_id": nil, "source_state": "tombstoned", "source_state_reason": "deleted_by_user",
		"artifact_preservation": "deleted_by_user", "provenance_visibility": "hidden"})
	f.write("users/other/deleted_conversations/foreign", rpcDoc{})
	// A two-letter query skips the recent-word scan and hydrates the index IDs directly.
	const direct = `{"query":"go","limit":1}`
	checkMCPView(t, f.call(f.key, "search_memories", direct), []string{"flight from source"}, nil)
	checkMCPView(t, f.call(f.key, "get_memories", "{}"), []string{"flight from mixed"}, nil)
	f.write(root+"deleted_conversations/removed", rpcDoc{})
	reject := []string{"flight from", "flight invalid", "index-secret", "isError"}
	checkMCPView(t, f.call(f.key, "search_memories", direct), []string{"flight unrelated"}, reject)
	// This search uses only the recently loaded window.
	f.write("users/"+f.uid, rpcDoc{"data_protection_level": "e2ee"})
	checkMCPView(t, f.call(f.key, "search_memories", `{"query":"flight","limit":2}`),
		[]string{"flight unrelated", "flight other owner"}, reject)
	checkMCPView(t, f.call(f.key, "search_memories", `{"query":"invalid"}`), []string{`"memories":[]`}, reject)
	checkMCPView(t, f.call(f.key, "search_memories", `{"query":"detached"}`), []string{"flight detached"}, reject)
	checkMCPView(t, f.call(f.key, "get_memories", `{"include_evidence":true}`),
		[]string{"flight unrelated", "flight other owner", "flight detached", `"returned_count":3`}, reject)
}

func TestMCPRPCMemoryConversationPaging(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	f.write(root+"deleted_conversations/gone", rpcDoc{"sync_merged_into": "other"})
	f.write("users/other/deleted_conversations/live", rpcDoc{})
	f.writeMany(30, func(i int) (string, rpcDoc) {
		return fmt.Sprintf("%smemories/removed-%d", root, i), rpcDoc{
			"content": "private history", "created_at": now.Add(-time.Duration(i) * time.Minute), "conversation_id": "gone",
		}
	})
	history := func(id string, age int, row rpcDoc) {
		row["created_at"] = now.Add(-time.Duration(age+30) * time.Minute)
		f.write(root+"memories/"+id, row)
	}
	history("bad", 1, rpcDoc{"content": "private malformed", "conversation_id": 7})
	history("mixed", 2, rpcDoc{"content": "private mixed", "updated_at": now.Add(-32 * time.Minute),
		"conversation_id": "live", "evidence": []rpcDoc{{"source_type": "conversation", "source_id": "gone"}}})
	history("detached", 3, rpcDoc{"content": "kept edit", "edited": true, "conversation_id": nil, "memory_id": nil, "evidence": []rpcDoc{}})
	history("hidden", 4, rpcDoc{"content": "private linked", "evidence": []rpcDoc{{"source_type": "chat", "conversation_id": "gone"}}})
	history("other", 5, rpcDoc{"content": "kept other", "conversation_id": "live"})
	const natural = `{"sort":"updated_desc","limit":1,"cursor":%q}`
	// Two hidden windows still advance the cursor. The third needs one refill.
	first := f.call(f.key, "get_memories", `{"sort":"updated_desc","limit":1}`)
	checkMCPView(t, first, []string{`"returned_count":0`, `"has_more":true`}, []string{"private"})
	second := f.call(f.key, "get_memories", fmt.Sprintf(natural, rpcCursor(t, first)))
	checkMCPView(t, second, []string{"kept edit"}, []string{"kept other", "private"})
	last := f.call(f.key, "get_memories", fmt.Sprintf(natural, rpcCursor(t, second)))
	checkMCPView(t, last, []string{"kept other", `"has_more":false`}, []string{"kept edit", "private", `"next_cursor":`})
	offset := f.call(f.key, "get_memories", `{"limit":1,"offset":1}`)
	checkMCPView(t, offset, []string{"kept other", `"scanned_count":2`, `"matched_count":2`}, []string{"kept edit", "private", `"next_cursor":`})
}
