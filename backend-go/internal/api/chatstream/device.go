package chatstream

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"slices"
	"strings"
)

// DeviceDispatch is called synchronously by an authorized tool after registering
// a fresh device call ID. The tool owns waiting for the correlated result.
type DeviceDispatch func(id string) error

func (s *stream) dispatch(names []string, c ToolCall) DeviceDispatch {
	sent := false
	return func(id string) error {
		if sent || id == "" || !slices.Contains(names, c.Name) {
			return errors.New("chatstream: invalid device dispatch")
		}
		sent = true
		args, err := deviceArguments(c.Arguments)
		if err != nil {
			return err
		}
		request := struct {
			ID        string          `json:"call_id"`
			Tool      string          `json:"tool"`
			Arguments json.RawMessage `json:"arguments"`
		}{id, c.Name, args}
		data, err := compact(request)
		if err != nil {
			return err
		}
		return s.frame("tool", base64.StdEncoding.EncodeToString([]byte(spaced(ascii(data)))))
	}
}

// Preserve argument order while dropping injected config and null parameters.
func deviceArguments(raw json.RawMessage) (json.RawMessage, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	opening, err := dec.Token()
	if err != nil || opening != json.Delim('{') {
		return nil, errors.New("chatstream: expected device object")
	}
	var b bytes.Buffer
	b.WriteByte('{')
	for dec.More() {
		key, err := dec.Token()
		if err != nil {
			return nil, err
		}
		var value json.RawMessage
		if err = dec.Decode(&value); err != nil {
			return nil, err
		}
		if key == "config" || string(value) == "null" {
			continue
		}
		if b.Len() > 1 {
			b.WriteByte(',')
		}
		name, err := compact(key)
		if err != nil {
			return nil, err
		}
		b.Write(name)
		b.WriteByte(':')
		b.Write(value)
	}
	b.WriteByte('}')
	return b.Bytes(), nil
}

// Device requests use Python's default json.dumps separators.
func spaced(data string) string {
	var b strings.Builder
	quoted, escaped := false, false
	for _, r := range data {
		b.WriteRune(r)
		switch {
		case escaped:
			escaped = false
		case r == '\\':
			escaped = true
		case r == '"':
			quoted = !quoted
		case !quoted && (r == ',' || r == ':'):
			b.WriteByte(' ')
		}
	}
	return b.String()
}
