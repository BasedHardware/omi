package chatreadstore

import (
	"slices"
	"strings"
	"testing"
)

func TestAnswerSourcesNamesEveryCitedConversation(t *testing.T) {
	t.Parallel()
	card := func(fields Row) Row { return Row{"content_blocks": []any{fields}} }
	for name, row := range map[string]Row{
		"cards":                 {"memories_id": []any{"c"}},
		"more than the cards":   {"cited_conversation_ids": []any{"c"}},
		"stored conversations":  {"memories": []any{Row{"id": "c"}}},
		"item link":             card(Row{"type": "itemLink", "kind": "conversation", "id": "c"}),
		"capture link":          card(Row{"type": "captureLink", "conversation_id": "c"}),
		"Mac citation":          card(Row{"type": "citation", "kind": "conversation", "sourceId": "c"}),
		"Mac capture":           card(Row{"subject": Row{"kind": "capture", "id": "c"}}),
		"edit receipt":          card(Row{"targetKind": "conversation", "targetId": "c"}),
		"metadata text":         {"metadata": `{"resources":[{"conversationId":"c"}]}`},
		"Windows evidence":      {"metadata": Row{"evidence": Row{"references": []any{Row{"referenceKind": "conversation", "sourceID": "c"}}}}},
		"evidence envelope":     {"evidence": Row{"references": []any{Row{"conversation_id": "c"}}}},
		"provenance":            {"provenance": []any{Row{"kind": "conversation", "id": "c"}}},
		"source_type":           {"evidence": []any{Row{"source_type": "conversation", "source_id": "c"}}},
		"one id that can't be":  {"memories_id": []any{"a/b", "..", "__x__", 7, "c"}},
		"named more than once":  {"memories_id": []any{"c", "c"}, "source_conversation_id": "c"},
		"Mac tool output":       card(Row{"type": "toolCall", "output": `{\"conversation_id\": \"c\", \"id\": \"t\"}`}),
		"Mac tool input":        card(Row{"type": "toolCall", "inputDetails": `{"conversationIds":["c", null]`}),
		"Mac citation guide":    card(Row{"type": "toolCall", "output": `[{"kind":"conversation","source_id":"c"}] task 0b1c2d3e-0000-4000-8000-000000000000`}),
		"conversation tool":     card(Row{"type": "toolCall", "name": "get_conversations", "output": `{"conversation_id":"c","source_id":null}`}),
		"conversation list":     card(Row{"type": "toolCall", "name": "searchConversations", "output": `{"conversation_ids":["c", "c"]}`}),
		"Mac tool chat":         card(Row{"type": "toolCall", "name": "get_conversations", "output": `{"conversationId":"c"}`}),
		"Mac tool cut off":      card(Row{"type": "toolCall", "name": "get_conversations", "output": `{"conversation_id":"c`}),
		"nested evidence":       {"metadata": `{"evidence":{"references":[{"kind":"segment","conversation_id":"c"}]}}`},
		"with a task card also": card(Row{"type": "itemLink", "kind": "task", "id": "t", "conversation_id": "c"}),
	} {
		row["sender"] = "ai"
		ids, tools := AnswerSources(row)
		if tool := strings.HasPrefix(name, "Mac tool") || name == "Mac citation guide"; tool {
			ids, tools = tools, ids
		}
		if !slices.Equal(ids, []string{"c"}) || len(tools) != 0 {
			t.Errorf("%s: %v %v", name, ids, tools)
		}
		row["sender"] = "human"
		if ids, tools := AnswerSources(row); ids != nil || tools != nil {
			t.Errorf("%s: the person's own message has sources: %v %v", name, ids, tools)
		}
	}
}
