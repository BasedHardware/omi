package chatextras

import (
	"encoding/json"
	"slices"
	"strings"
	"unicode"
)

func directModel(alias string) string {
	switch alias {
	case "omi-sonnet", "claude-sonnet-4-6", "claude-sonnet-4-20250514":
		return "claude-sonnet-4-6"
	case "omi-opus", "claude-opus-4-6", "claude-opus-4-20250514":
		return "claude-opus-4-6"
	case "claude-haiku-4-5", "claude-haiku-4-5-20251001":
		return "claude-haiku-4-5"
	}
	return ""
}

type history struct {
	system           string
	turns            []object
	pending, results []object
	unanswered       map[string]bool
}

// Results must immediately follow an assistant tool round, which itself needs a user turn.
func (h *history) flush() {
	if len(h.pending) == 0 {
		return
	}
	if len(h.turns) > 0 {
		kept := slices.DeleteFunc(h.pending, func(b object) bool { return b["type"] == "tool_use" && h.unanswered[stringOf(b["id"])] })
		if len(kept) > 0 {
			h.turns = append(h.turns, object{"role": "assistant", "content": kept})
			h.turns = append(h.turns, h.results...)
		}
	}
	h.pending, h.results, h.unanswered = nil, nil, nil
}

func (h *history) assistant(m object) string {
	var blocks []object
	if text := flat(m["content"]); text != "" {
		blocks = append(blocks, object{"type": "text", "text": text})
	}
	missing := map[string]bool{}
	for _, v := range list(m["tool_calls"]) {
		call := asObject(v)
		f := asObject(call["function"])
		id, idOK := call["id"].(string)
		name, nameOK := f["name"].(string)
		args, argsOK := f["arguments"].(string)
		if !idOK || !nameOK || !argsOK {
			return "invalid assistant tool call"
		}
		var input any
		if !decode([]byte(args), &input, false) {
			input = object{}
		}
		blocks = append(blocks, object{"type": "tool_use", "id": id, "name": name, "input": input})
		missing[id] = true
	}
	if len(blocks) == 0 {
		return ""
	}
	h.flush()
	if len(missing) > 0 {
		h.pending, h.unanswered = blocks, missing
	} else if len(h.turns) > 0 {
		h.turns = append(h.turns, object{"role": "assistant", "content": blocks})
	}
	return ""
}

func (h *history) user(content any) string {
	var blocks []object
	for _, item := range list(content) {
		b := asObject(item)
		switch b["type"] {
		case "text":
			if text := stringOf(b["text"]); text != "" {
				blocks = append(blocks, object{"type": "text", "text": text})
			}
		case "image_url":
			link := stringOf(asObject(b["image_url"])["url"])
			raw, ok := strings.CutPrefix(link, "data:")
			media, data, found := strings.Cut(raw, ";base64,")
			if !ok || !found {
				continue
			}
			if !validImageLink(link) {
				return "Invalid request parameters."
			}
			blocks = append(blocks, object{"type": "image", "source": object{"type": "base64", "media_type": media, "data": data}})
		}
	}
	if len(blocks) > 0 {
		content = blocks
	} else if stringOf(content) == "" {
		return ""
	}
	h.flush()
	h.turns = append(h.turns, object{"role": "user", "content": content})
	return ""
}

func (h *history) turn(m object) string {
	role, ok := m["role"].(string)
	if !ok {
		return "messages must contain role objects"
	}
	switch role {
	case "system", "developer":
		h.system = flat(m["content"])
	case "assistant":
		return h.assistant(m)
	case "user":
		return h.user(m["content"])
	case "tool":
		id, valid := m["tool_call_id"].(string)
		if !valid {
			return "tool message missing tool_call_id"
		}
		if h.unanswered[id] {
			delete(h.unanswered, id)
			result := object{"type": "tool_result", "tool_use_id": id, "content": flat(m["content"])}
			h.results = append(h.results, object{"role": "user", "content": []object{result}})
		}
	default:
		return "unsupported message role: " + role
	}
	return ""
}

func directLimit(body object) int64 {
	value, ok := body["max_completion_tokens"]
	if !ok {
		value, ok = body["max_tokens"]
	}
	if !ok {
		return 8192
	}
	n, valid := value.(json.Number)
	if !valid || strings.ContainsAny(n.String(), ".eE-") {
		return 0
	}
	if len(n.String()) > 5 {
		return 16384
	}
	count, err := n.Int64()
	if err != nil {
		return 0
	}
	return min(count, 16384)
}

func directBody(body object, search bool) (object, string) {
	model := directModel(stringOf(body["model"]))
	if model == "" {
		return nil, "unsupported model"
	}
	messages, ok := body["messages"].([]any)
	if !ok {
		return nil, "messages must be an array"
	}
	var h history
	for _, m := range messages {
		if problem := h.turn(asObject(m)); problem != "" {
			return nil, problem
		}
	}
	h.flush()
	if len(h.turns) == 0 {
		return nil, "messages must contain at least one user or assistant message"
	}
	maximum := directLimit(body)
	if maximum < 1 {
		return nil, "max_tokens must be a positive integer"
	}
	out := object{"model": model, "max_tokens": maximum, "messages": h.turns, "cache_control": object{"type": "ephemeral", "ttl": "1h"}}
	if strings.TrimSpace(h.system) != "" {
		out["system"] = h.system
	}
	if temperature, valid := body["temperature"].(json.Number); valid {
		out["temperature"] = temperature
	}
	if !directTools(out, body, search && !strings.HasPrefix(model, "claude-haiku")) {
		return nil, "Invalid request parameters."
	}
	return out, ""
}

func directTools(out, body object, search bool) bool {
	var choice object
	switch v := body["tool_choice"]; v {
	case nil:
	case "none":
		return true
	case "auto":
		choice = object{"type": "auto"}
	case "required":
		choice = object{"type": "any"}
	default:
		name, ok := asObject(asObject(v)["function"])["name"].(string)
		if !ok || asObject(v)["type"] != "function" {
			return false
		}
		choice = object{"type": "tool", "name": name}
	}
	tools := []object{}
	if search {
		system := strings.TrimRightFunc(stringOf(out["system"]), unicode.IsSpace)
		if system != "" {
			system += "\n\n"
		}
		out["system"] = system + searchPolicy
		tools = append(tools, object{"type": "web_search_20250305", "name": "web_search", "max_uses": 5, "allowed_callers": []string{"direct"}})
	}
	client, ok := body["tools"].([]any)
	if !ok && !search {
		return true
	}
	for _, v := range client {
		t := asObject(v)
		f := asObject(t["function"])
		name, valid := f["name"].(string)
		if !valid || t["type"] != "function" {
			continue
		}
		schema, provided := f["parameters"]
		if !provided {
			schema = object{"type": "object", "properties": object{}}
		}
		tools = append(tools, object{"name": name, "description": f["description"], "input_schema": schema})
	}
	out["tools"] = tools
	if choice != nil && len(tools) > 0 {
		out["tool_choice"] = choice
	}
	return true
}
