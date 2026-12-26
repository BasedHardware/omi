package chatextras

import (
	"encoding/json"
	"strconv"
	"strings"
)

func has(m object, k string) bool { _, ok := m[k]; return ok }
func alt(m object, a, b string) any {
	switch v := m[a].(type) {
	case nil:
		return m[b]
	case bool:
		if !v {
			return m[b]
		}
	case string:
		if v == "" {
			return m[b]
		}
	case []any:
		if len(v) == 0 {
			return m[b]
		}
	case object:
		if len(v) == 0 {
			return m[b]
		}
	case json.Number:
		if n, err := v.Float64(); err == nil && n == 0 {
			return m[b]
		}
	}
	return m[a]
}
func normalizeSchema(v any) any {
	m := asObject(v)
	if m == nil {
		return v
	}
	out := object{}
	for k, value := range m {
		switch k {
		case "nullable":
			continue
		case "type":
			if s, ok := value.(string); ok {
				value = strings.ToLower(s)
			}
		case "properties", "patternProperties", "$defs", "definitions", "dependentSchemas":
			for name, nested := range asObject(value) {
				asObject(value)[name] = normalizeSchema(nested)
			}
		case "allOf", "anyOf", "oneOf", "prefixItems":
			for i, nested := range list(value) {
				list(value)[i] = normalizeSchema(nested)
			}
		case "additionalItems", "additionalProperties", "contains", "else", "if", "items", "not", "propertyNames", "then", "unevaluatedItems", "unevaluatedProperties":
			value = normalizeSchema(value)
		}
		out[k] = value
	}
	if m["nullable"] == true && out["type"] != nil {
		return object{"anyOf": []object{out, {"type": "null"}}}
	}
	return out
}

func proxyTools(tools []any) []object {
	var out []object
	for _, item := range tools {
		for _, raw := range list(alt(asObject(item), "functionDeclarations", "function_declarations")) {
			d := asObject(raw)
			name, ok := d["name"].(string)
			if !ok {
				continue
			}
			f := object{"name": name}
			if desc, ok := d["description"].(string); ok {
				f["description"] = desc
			}
			if args := asObject(d["parameters"]); args != nil {
				f["parameters"] = normalizeSchema(args)
			}
			out = append(out, object{"type": "function", "function": f})
		}
	}
	return out
}

func proxyChoice(cfg object) any {
	fn := asObject(alt(cfg, "functionCallingConfig", "function_calling_config"))
	switch fn["mode"] {
	case "ANY", "MODE_ANY":
		if names := list(alt(fn, "allowedFunctionNames", "allowed_function_names")); len(names) > 0 {
			if name, ok := names[0].(string); ok {
				return object{"type": "function", "function": object{"name": name}}
			}
		}
		return "required"
	case "AUTO", "MODE_AUTO":
		return "auto"
	case "NONE", "MODE_NONE":
		return "none"
	}
	return nil
}

func generation(cfg, out object) {
	provided := false
	for _, k := range []string{"maxOutputTokens", "max_output_tokens"} {
		if v, ok := nonnegative(cfg[k]); ok {
			provided = true
			if v > 2048 {
				cfg[k] = json.Number("2048")
			}
		}
	}
	output := cfg["maxOutputTokens"]
	if !has(cfg, "maxOutputTokens") {
		output = cfg["max_output_tokens"]
	}
	if !provided {
		out["max_completion_tokens"] = 2048
	} else if n, ok := output.(json.Number); ok && !strings.ContainsAny(n.String(), ".eE") {
		out["max_completion_tokens"] = n
	}
	for key, v := range (object{"temperature": cfg["temperature"], "top_p": alt(cfg, "topP", "top_p")}) {
		switch v.(type) {
		case bool, json.Number:
			out[key] = v
		}
	}
	if stop := list(alt(cfg, "stopSequences", "stop_sequences")); len(stop) > 0 {
		out["stop"] = stop
	}
	if thinking := proxyThinking(cfg); thinking != nil {
		out["google"] = object{"thinking_config": thinking}
	}
	schema := asObject(alt(cfg, "responseSchema", "response_schema"))
	if schema != nil {
		out["response_format"] = object{"type": "json_schema", "json_schema": object{"name": "desktop_response", "schema": normalizeSchema(schema)}}
	} else if alt(cfg, "responseMimeType", "response_mime_type") == "application/json" {
		out["response_format"] = object{"type": "json_object"}
	}
}

func proxyThinking(cfg object) object {
	if !has(cfg, "thinkingConfig") && !has(cfg, "thinking_config") {
		return object{"thinking_budget": 1024}
	}
	m := asObject(alt(cfg, "thinkingConfig", "thinking_config"))
	switch v := alt(m, "thinkingLevel", "thinking_level"); v {
	case "minimal", "low", "medium", "high":
		return object{"thinking_level": v}
	}
	v, ok := m["thinkingBudget"]
	if !ok {
		v = m["thinking_budget"]
	}
	switch n := v.(type) {
	case bool:
		return object{"thinking_budget": n}
	case json.Number:
		if !strings.ContainsAny(n.String(), ".eE") {
			return object{"thinking_budget": n}
		}
	}
	return nil
}

type geminiHistory struct {
	messages []object
	names    []string
	ids      map[string][]string
	ordinal  int
}

func textParts(parts []any, sep string) string {
	var texts []string
	for _, item := range parts {
		if t := stringOf(asObject(item)["text"]); t != "" {
			texts = append(texts, t)
		}
	}
	return strings.Join(texts, sep)
}

func (h *geminiHistory) result(response object) {
	name := stringOf(response["name"])
	if name == "" {
		for _, n := range h.names {
			if len(h.ids[n]) > 0 {
				name = n
				break
			}
		}
	}
	if name == "" {
		name = "fn"
	}
	id := "call_" + name + "_" + strconv.Itoa(max(h.ordinal-1, 0))
	if queue := h.ids[name]; len(queue) > 0 {
		id = queue[0]
		h.ids[name] = queue[1:]
	}
	h.messages = append(h.messages, object{"role": "tool", "tool_call_id": id, "name": name, "content": argsString(response["response"])})
}

func argsString(v any) string {
	if m := asObject(v); m != nil {
		raw, err := asciiValue(m)
		if err != nil {
			return "{}"
		}
		var b strings.Builder
		quoted, escaped := false, false
		for _, r := range raw {
			b.WriteRune(r)
			if escaped {
				escaped = false
				continue
			}
			switch r {
			case '\\':
				escaped = true
			case '"':
				quoted = !quoted
			case ',', ':':
				if !quoted {
					b.WriteByte(' ')
				}
			}
		}
		return b.String()
	}
	return "{}"
}

func (h *geminiHistory) call(part object) object {
	f := asObject(part["functionCall"])
	if f == nil {
		return nil
	}
	name := stringOf(f["name"])
	id := "call_" + name + "_" + strconv.Itoa(h.ordinal)
	h.ordinal++
	if name != "" {
		if _, exists := h.ids[name]; !exists {
			h.names = append(h.names, name)
		}
		h.ids[name] = append(h.ids[name], id)
	}
	call := object{"id": id, "type": "function", "function": object{"name": name, "arguments": argsString(f["args"])}}
	if sig := stringOf(alt(part, "thoughtSignature", "thought_signature")); sig != "" {
		call["extra_content"] = object{"google": object{"thought_signature": sig}}
	}
	return call
}

func proxyParts(parts []any) []object {
	out := []object{}
	for _, v := range parts {
		b := asObject(v)
		if text, ok := b["text"].(string); ok {
			out = append(out, object{"type": "text", "text": text})
			continue
		}
		if !has(b, "inlineData") && !has(b, "inline_data") {
			continue
		}
		data := asObject(alt(b, "inlineData", "inline_data"))
		mime := stringOf(alt(data, "mimeType", "mime_type"))
		if mime == "" && data != nil {
			mime = "image/jpeg"
		}
		link := "data:" + mime + ";base64," + stringOf(data["data"])
		out = append(out, object{"type": "image_url", "image_url": object{"url": link}})
	}
	return out
}

func (h *geminiHistory) turn(m object) {
	parts := list(m["parts"])
	responded := false
	for _, v := range parts {
		if b := asObject(v); has(b, "functionResponse") {
			h.result(asObject(b["functionResponse"]))
			responded = true
		}
	}
	if responded {
		return
	}
	if m["role"] == "model" || m["role"] == "assistant" {
		var calls []object
		for _, v := range parts {
			if call := h.call(asObject(v)); call != nil {
				calls = append(calls, call)
			}
		}
		if len(calls) > 0 {
			msg := object{"role": "assistant", "content": nil, "tool_calls": calls}
			if text := textParts(parts, ""); text != "" {
				msg["content"] = text
			}
			h.messages = append(h.messages, msg)
		} else if blocks := proxyParts(parts); len(blocks) > 0 {
			h.messages = append(h.messages, object{"role": "assistant", "content": blocks})
		}
		return
	}
	h.messages = append(h.messages, object{"role": "user", "content": proxyParts(parts)})
}

func (r proxyCall) chatBody(body object) object {
	h := geminiHistory{ids: map[string][]string{}}
	system := list(asObject(alt(body, "systemInstruction", "system_instruction"))["parts"])
	for _, v := range list(body["contents"]) {
		if m := asObject(v); m["role"] == "system" {
			system = append(system, list(m["parts"])...)
		}
	}
	if text := textParts(system, "\n"); text != "" {
		h.messages = append(h.messages, object{"role": "system", "content": text})
	}
	for _, v := range list(body["contents"]) {
		if m := asObject(v); m != nil && m["role"] != "system" {
			h.turn(m)
		}
	}
	if len(h.messages) == 0 {
		h.messages = []object{{"role": "user", "content": []object{{"type": "text", "text": ""}}}}
	}
	out := object{"model": r.route, "messages": h.messages, "stream": r.stream}
	generation(asObject(alt(body, "generationConfig", "generation_config")), out)
	if tools := proxyTools(list(body["tools"])); len(tools) > 0 {
		out["tools"] = tools
	}
	if choice := proxyChoice(asObject(alt(body, "toolConfig", "tool_config"))); choice != nil {
		out["tool_choice"] = choice
	}
	return out
}
