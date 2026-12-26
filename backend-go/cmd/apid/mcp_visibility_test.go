package main

import (
	"fmt"
	"testing"
	"time"
)

func TestTaskToolsHideDeletedSources(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC().Truncate(time.Second)
	f.write(root+"deleted_conversations/removed", rpcDoc{"id": "removed"})
	for _, id := range []string{"removed", "kept"} {
		f.write(root+"action_items/"+id, rpcDoc{"description": "orchard " + id, "completed": false, "conversation_id": id, "created_at": now, "updated_at": now})
	}
	for _, args := range []string{`{"completed":false}`, fmt.Sprintf(`{"updated_since":%q}`, now.Format(time.RFC3339))} {
		checkMCPView(t, f.call(f.key, "get_action_items", args), []string{"orchard kept"}, []string{"orchard removed", "isError"})
	}
	checkMCPView(t, f.call(f.key, "search_action_items", `{"query":"orchard"}`), []string{"orchard kept"}, []string{"orchard removed", "isError"})
}

func TestMCPRecapAndMemoryMarkers(t *testing.T) {
	f := newRPC(t)
	f.grant("app", "key")
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	f.write(root+"deleted_conversations/removed", rpcDoc{"id": "removed"})
	for i, id := range []string{"removed", "kept"} {
		f.write(root+"daily_summaries/"+id, rpcDoc{"id": id, "date": fmt.Sprintf("2026-07-0%d", 3-i), "headline": "orchard recap " + id, "created_at": now, "conversation_refs": []rpcDoc{{"id": id}}})
		f.write(root+"memory_items/"+id, rpcDoc{"memory_id": id, "uid": f.uid, "visibility": "private", "version": 1, "tier": "short_term", "status": "active", "processing_state": "processed", "content": "orchard memory " + id, "source_state": "active", "user_asserted": true, "sensitivity_labels": []string{}, "captured_at": now, "updated_at": now, "expires_at": now.Add(time.Hour), "evidence": []rpcDoc{{"evidence_id": "ev", "source_type": "conversation", "source_id": id, "source_version": "1", "artifact_preservation": "preserved"}}})
	}
	for _, args := range []string{"{}", `{"start_date":"2026-07-02","end_date":"2026-07-03"}`} {
		checkMCPView(t, f.call(f.key, "get_daily_summaries", args), []string{"orchard recap kept"}, []string{"orchard recap removed", "isError"})
	}
	for _, out := range []string{f.call(f.key, "get_memories", "{}"), f.call(f.key, "search_memories", `{"query":"orchard"}`)} {
		checkMCPView(t, out, []string{"orchard memory kept"}, []string{"orchard memory removed", "isError"})
	}
}

func TestMarkerFailureTools(t *testing.T) {
	f := newRPC(t)
	root := "users/" + f.uid + "/"
	now := time.Now().UTC()
	f.write(root+"action_items/task", rpcDoc{"description": "orchard", "conversation_id": "a/b", "created_at": now, "updated_at": now, "completed": false})
	f.write(root+"daily_summaries/r", rpcDoc{"date": "2026-07-01", "headline": "orchard", "conversation_refs": []rpcDoc{{"id": "a/b"}}})
	for tool, args := range map[string]string{"get_action_items": "{}", "search_action_items": `{"query":"orchard"}`, "get_daily_summaries": "{}"} {
		t.Run(tool, func(t *testing.T) {
			checkMCPView(t, f.call(f.key, tool, args), []string{"unavailable"}, []string{"orchard", "internal"})
		})
	}
}
