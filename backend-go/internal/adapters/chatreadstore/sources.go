package chatreadstore

import (
	"encoding/json"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

// Firestore refuses to look these ids up, so they name no conversation.
var reservedID = regexp.MustCompile(`(?s)^__.*__$`)

// A Mac tool call keeps its input and output as text that can be cut anywhere. Only an id it calls a
// source counts: another one can be a task.
var (
	toolSources = regexp.MustCompile(`(?i)(?:source|conversation)_?ids?[\\"\s:=]+(\[[^\]]*|[^\\"/\s,\[\]{}]+)`)
	listedIDs   = regexp.MustCompile(`[^\\"/\s,\[\]{}]+`)
	// What a tool that reads conversations calls one. An id at the end of the text can be cut short.
	toolConversations = regexp.MustCompile(`(?i)conversation_ids?[\\"\s:=]+(\[[^\]]*\]|[^\\"/\s,:=\[\]{}]+[\\"\s,\]}])`)
)

// AnswerSources lists the conversations a stored answer cites, as answer_sources does in
// backend/database/conversation_sources.py. The person's own messages are their own words.
// tools holds the ids that only a tool call names: those can be something else than a conversation.
func AnswerSources(row Row) (ids, tools []string) {
	if row["sender"] == "human" {
		return nil, nil
	}
	seen := map[string]bool{}
	add := func(value any, tool bool) {
		id, ok := value.(string)
		if !ok || !segment(id) || len(id) > 1500 || !utf8.ValidString(id) || reservedID.MatchString(id) {
			return
		}
		if tool {
			tools = append(tools, id)
		} else if !seen[id] {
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
	slices.Sort(tools)
	tools = slices.DeleteFunc(slices.Compact(tools), func(id string) bool { return seen[id] })
	return ids, tools
}

// cited walks cards, evidence and provenance: every shape names a conversation by one of these fields.
func cited(value any, add func(id any, tool bool)) {
	switch node := value.(type) {
	case []any:
		for _, item := range node {
			cited(item, add)
		}
	case Row:
		named(node, add)
		if node["type"] == "toolCall" {
			toolCall(node, toolSources, func(id string) { add(id, true) })
			if name, ok := node["name"].(string); ok && strings.Contains(strings.ToLower(name), "conversation") {
				toolCall(node, toolConversations, func(id string) { add(id, false) })
			}
		}
		for _, item := range node {
			cited(item, add)
		}
	}
}

func named(node Row, add func(id any, tool bool)) {
	for _, key := range []string{"conversation_id", "conversationId", "source_conversation_id"} {
		add(node[key], false)
	}
	for _, key := range []string{"memories_id", "cited_conversation_ids"} {
		for _, id := range optional[[]any](node[key]) {
			add(id, false)
		}
	}
	for _, linked := range optional[[]any](node["memories"]) {
		add(optional[Row](linked)["id"], false)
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
			add(node[typed[2]], false)
		}
	}
}

func toolCall(node Row, sources *regexp.Regexp, add func(id string)) {
	for _, key := range []string{"inputDetails", "output"} {
		text, ok := node[key].(string)
		if !ok {
			continue
		}
		for _, match := range sources.FindAllStringSubmatch(text, -1) {
			for _, id := range listedIDs.FindAllString(match[1], -1) {
				if lower := strings.ToLower(id); lower != "null" && lower != "none" {
					add(id)
				}
			}
		}
	}
}
