package chatextras

import (
	"encoding/base64"
	"strings"
)

const (
	agentLane      = "omi:auto:chat-agent"
	structuredLane = "omi:auto:chat-structured"
	searchLane     = "omi:auto:web-search"
)

func asObject(v any) object {
	if x, ok := v.(object); ok {
		return x
	}
	return nil
}
func list(v any) []any {
	if x, ok := v.([]any); ok {
		return x
	}
	return nil
}
func stringOf(v any) string {
	if x, ok := v.(string); ok {
		return x
	}
	return ""
}
func managedLane(body object) (string, bool) {
	v, exists := body["model"]
	model, ok := v.(string)
	if exists && !ok {
		return "", false
	}
	switch strings.ToLower(strings.TrimSpace(model)) {
	case "", "omi-sonnet", "omi-opus", "omi-luna", "omi-auto", agentLane, "claude-sonnet-4-6", "claude-sonnet-4-20250514", "claude-opus-4-6", "claude-opus-4-20250514":
		return agentLane, false
	case structuredLane, "omi-structured", "claude-haiku-4-5-20251001", "claude-haiku-4-5":
		return structuredLane, false
	case "omi-luna-think":
		return agentLane, true
	default:
		return "", false
	}
}

func dropScreen(text string) string {
	parts := strings.Split(text, screenFirstLine)
	if len(parts) == 1 {
		return text
	}
	var clean strings.Builder
	clean.WriteString(parts[0])
	for _, part := range parts[1:] {
		_, tail, _ := strings.Cut(part, "\n\n")
		clean.WriteString(tail)
	}
	return clean.String()
}

func cleanMessages(messages []any) bool {
	marked := false
	for _, m := range messages {
		msg := asObject(m)
		if text, ok := msg["content"].(string); ok {
			msg["content"] = dropScreen(text)
		}
		for _, item := range list(msg["content"]) {
			block := asObject(item)
			if _, ok := block["prompt_cache_breakpoint"]; ok {
				marked = true
			}
			if text, ok := block["text"].(string); ok {
				block["text"] = dropScreen(text)
			}
		}
	}
	return marked
}

func userBlocks(content any) (any, bool) {
	var blocks []any
	for _, item := range list(content) {
		b := asObject(item)
		switch b["type"] {
		case "text":
			if text, ok := b["text"].(string); ok {
				blocks = append(blocks, object{"type": "text", "text": text})
			}
		case "image_url":
			img, ok := b["image_url"].(object)
			if !ok {
				continue
			}
			link := stringOf(img["url"])
			if !validImageLink(link) {
				return nil, false
			}
			blocks = append(blocks, object{"type": "image_url", "image_url": object{"url": link}})
		}
	}
	if len(blocks) == 0 {
		return stringOf(content), true
	}
	return blocks, true
}

func validImageLink(link string) bool {
	if strings.HasPrefix(link, "https://") {
		return true
	}
	raw, ok := strings.CutPrefix(link, "data:")
	_, data, found := strings.Cut(raw, ";base64,")
	if !ok || !found || strings.ContainsAny(data, "\r\n") {
		return false
	}
	_, err := base64.StdEncoding.DecodeString(data)
	return err == nil
}

func translateMessages(body object) ([]object, bool) {
	messages, ok := body["messages"].([]any)
	if !ok {
		return nil, false
	}
	translated := make([]object, 0, len(messages))
	for _, raw := range messages {
		m := asObject(raw)
		role, valid := m["role"].(string)
		if !valid {
			return nil, false
		}
		if role == "user" {
			m["content"], valid = userBlocks(m["content"])
			if !valid {
				return nil, false
			}
		} else if m["content"] == nil {
			m["content"] = ""
		}
		translated = append(translated, m)
	}
	return translated, true
}

func translate(body object, lane string, thinking, marked bool) (object, bool) {
	translated, ok := translateMessages(body)
	if !ok {
		return nil, false
	}
	out := object{"model": lane, "messages": translated}
	for _, key := range forwardParams() {
		if v, present := body[key]; present {
			out[key] = v
		}
	}
	if thinking || lane == searchLane {
		delete(out, "tools")
		delete(out, "tool_choice")
	}
	switch {
	case lane == searchLane:
		out["messages"] = searchMessages(translated)
	case thinking:
		effort, valid := body["reasoning_effort"].(string)
		effort = strings.TrimSpace(effort)
		if body["reasoning_effort"] != nil && !valid {
			return nil, false
		}
		if effort == "" {
			effort = "high"
		}
		if effort != "high" && effort != "xhigh" {
			return nil, false
		}
		out["reasoning_effort"] = effort
	case lane == structuredLane && !marked && out["prompt_cache_key"] == nil && out["prompt_cache_options"] == nil:
		out["prompt_cache_options"] = object{"mode": "explicit", "ttl": "30m"}
	}
	return out, true
}
