package chatextras

import (
	"bytes"
	"encoding/json"
	"slices"
)

// Keep caller order in copied objects, including schemas and nested tool calls.
// Python overwrites duplicate keys in place, retaining their first position.
type wireObject struct {
	keys []string
	raw  map[string]json.RawMessage
}

func parseWire(data []byte) (wireObject, error) {
	var w wireObject
	d := json.NewDecoder(bytes.NewReader(data))
	if tok, err := d.Token(); err != nil || tok != json.Delim('{') {
		return w, errReply
	}
	for d.More() {
		tok, err := d.Token()
		if err != nil {
			return w, err
		}
		key, ok := tok.(string)
		if !ok {
			return w, errReply
		}
		var raw json.RawMessage
		if err = d.Decode(&raw); err != nil {
			return w, err
		}
		w.set(key, raw)
	}
	return w, nil
}

func (w *wireObject) set(key string, raw json.RawMessage) {
	if w.raw == nil {
		w.raw = make(map[string]json.RawMessage)
	}
	if _, ok := w.raw[key]; !ok {
		w.keys = append(w.keys, key)
	}
	w.raw[key] = raw
}

func (w *wireObject) MarshalJSON() ([]byte, error) {
	buf := []byte{'{'}
	for i, k := range w.keys {
		if i > 0 {
			buf = append(buf, ',')
		}
		key, err := json.Marshal(k)
		if err != nil {
			return nil, err
		}
		buf = append(buf, key...)
		buf = append(buf, ':')
		buf = append(buf, w.raw[k]...)
	}
	return append(buf, '}'), nil
}

// MarshalGateway applies the allowlist and translations before copying any raw
// fields. Model, messages and generated options follow the forwardable fields.
func (r GatewayRequest) MarshalGateway() ([]byte, error) {
	if r.Body == nil {
		return nil, nil
	}
	input, err := parseWire(r.raw)
	if err != nil {
		return nil, err
	}
	var out wireObject
	forward := forwardParams()
	for _, key := range input.keys {
		if _, ok := r.Body[key]; ok && slices.Contains(forward, key) {
			out.set(key, input.raw[key])
		}
	}
	for _, key := range []string{"model", "messages", "reasoning_effort", "prompt_cache_options"} {
		v, ok := r.Body[key]
		if !ok {
			continue
		}
		if key == "messages" {
			v, err = wireMessages(input.raw[key], v)
			if err != nil {
				return nil, err
			}
		} else if key == "prompt_cache_options" && input.raw[key] != nil && !bytes.Equal(input.raw[key], []byte("null")) {
			continue
		}
		raw, e := encodeWire(v)
		if e != nil {
			return nil, e
		}
		out.set(key, raw)
	}
	return encodeWire(&out)
}

func encodeWire(value any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return nil, err
	}
	return bytes.TrimSpace(buf.Bytes()), nil
}

func wireMessages(raw []byte, value any) ([]wireObject, error) {
	var original []json.RawMessage
	messages, ok := value.([]object)
	if !ok || json.Unmarshal(raw, &original) != nil || len(original) > len(messages) {
		return nil, errReply
	}
	out := make([]wireObject, len(messages))
	offset := len(messages) - len(original)
	for i, m := range messages {
		var err error
		if i < offset {
			// Web search inserted a system message.
			out[i].set("role", json.RawMessage(`"system"`))
		} else {
			out[i], err = parseWire(original[i-offset])
			if err != nil {
				return nil, err
			}
		}
		content, err := wireContent(out[i].raw["content"], m)
		if err != nil {
			return nil, err
		}
		out[i].set("content", content)
	}
	return out, nil
}

func wireContent(raw []byte, m object) ([]byte, error) {
	blocks, ok := m["content"].([]any)
	if !ok {
		if asObject(m["content"]) != nil {
			return raw, nil
		}
		return encodeWire(m["content"])
	}
	if m["role"] == "user" {
		return wireUserBlocks(blocks)
	}
	return wireOtherBlocks(raw, blocks)
}

// Python rebuilds user blocks with type first, discarding unknown fields.
func wireUserBlocks(blocks []any) ([]byte, error) {
	type part struct {
		Kind  string `json:"type"`
		Text  any    `json:"text,omitempty"`
		Image any    `json:"image_url,omitempty"`
	}
	parts := make([]part, len(blocks))
	for i, item := range blocks {
		block := asObject(item)
		parts[i] = part{stringOf(block["type"]), block["text"], block["image_url"]}
	}
	return encodeWire(parts)
}

func wireOtherBlocks(raw []byte, blocks []any) ([]byte, error) {
	var parts []json.RawMessage
	if json.Unmarshal(raw, &parts) != nil || len(parts) != len(blocks) {
		return nil, errReply
	}
	for i, item := range blocks {
		if text, has := asObject(item)["text"].(string); has {
			part, err := parseWire(parts[i])
			if err != nil {
				return nil, err
			}
			data, err := encodeWire(text)
			if err != nil {
				return nil, err
			}
			part.set("text", data)
			parts[i], err = encodeWire(&part)
			if err != nil {
				return nil, err
			}
		}
	}
	return encodeWire(parts)
}
