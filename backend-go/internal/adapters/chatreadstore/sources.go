package chatreadstore

import (
	"encoding/json"
	"regexp"
	"strings"
	"unicode/utf8"
)

// Firestore refuses to look these ids up, so they name no conversation.
var reservedID = regexp.MustCompile(`(?s)^__.*__$`)

// AnswerSources lists the conversations a stored answer cites, as answer_sources does in
// backend/database/conversation_sources.py. The person's own messages are their own words.
func AnswerSources(row Row) []string {
	if row["sender"] == "human" {
		return nil
	}
	seen := map[string]bool{}
	var ids []string
	add := func(value any) {
		id, ok := value.(string)
		if ok && segment(id) && !seen[id] && len(id) <= 1500 && utf8.ValidString(id) && !reservedID.MatchString(id) {
			seen[id], ids = true, append(ids, id)
		}
	}
	cited(row, add)
	if raw, ok := row["metadata"].(string); ok && strings.HasPrefix(strings.TrimSpace(raw), "{") {
		var metadata Row
		if json.Unmarshal([]byte(raw), &metadata) == nil {
			cited(metadata, add)
		}
	}
	return ids
}

// cited walks cards, evidence and provenance: every shape names a conversation by one of these fields.
func cited(value any, add func(any)) {
	switch node := value.(type) {
	case []any:
		for _, item := range node {
			cited(item, add)
		}
	case Row:
		for _, key := range []string{"conversation_id", "conversationId", "source_conversation_id"} {
			add(node[key])
		}
		for _, key := range []string{"memories_id", "cited_conversation_ids"} {
			for _, id := range optional[[]any](node[key]) {
				add(id)
			}
		}
		for _, linked := range optional[[]any](node["memories"]) {
			add(optional[Row](linked)["id"])
		}
		for _, typed := range [][3]string{
			{"kind", "conversation", "id"},
			{"kind", "conversation", "sourceId"},
			{"kind", "capture", "id"},
			{"source_type", "conversation", "source_id"},
			{"targetKind", "conversation", "targetId"},
			{"referenceKind", "conversation", "sourceID"},
		} {
			if node[typed[0]] == typed[1] {
				add(node[typed[2]])
			}
		}
		for _, item := range node {
			cited(item, add)
		}
	}
}
