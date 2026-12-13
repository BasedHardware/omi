package gatewaypolicy

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"unicode/utf8"
)

// SHA256Hex is the digest the rules take for the canary bucket and the cache keys: the
// lower-case hexadecimal SHA-256 of material's bytes.
func SHA256Hex(material string) string {
	sum := sha256.Sum256([]byte(material))
	return hex.EncodeToString(sum[:])
}

// DecodeBody decodes a JSON request body into the dynamic values the rules read. Numbers
// are kept as written (json.Number), so that 64 and 64.0 stay different, as they are in
// Python. The body must be one JSON object and nothing else.
func DecodeBody(data []byte) (map[string]any, error) {
	if !utf8.Valid(data) {
		return nil, errors.New("request body: invalid UTF-8")
	}
	decoder := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(data, []byte("\xef\xbb\xbf"))))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, fmt.Errorf("request body: %w", err)
	}
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, errors.New("request body: data after the JSON value")
	}
	body, ok := value.(map[string]any)
	if !ok {
		return nil, errors.New("request body: not a JSON object")
	}
	return body, nil
}

// QuestionOrder returns the names under "questions" in a decision-model request body, in
// the order the caller wrote them; a repeated name keeps its first position. The
// decision-model rules report the first invalid question, and a Go map has no order.
// It returns nil when the body has no "questions" object.
func QuestionOrder(data []byte) []string {
	var top map[string]json.RawMessage
	if err := json.Unmarshal(bytes.TrimPrefix(data, []byte("\xef\xbb\xbf")), &top); err != nil {
		return nil
	}
	decoder := json.NewDecoder(bytes.NewReader(top["questions"]))
	if token, err := decoder.Token(); err != nil || token != json.Delim('{') {
		return nil
	}
	var order []string
	seen := map[string]bool{}
	for decoder.More() {
		token, err := decoder.Token()
		name, isName := token.(string)
		if err != nil || !isName {
			return order
		}
		if !seen[name] {
			seen[name] = true
			order = append(order, name)
		}
		var skipped json.RawMessage
		if decoder.Decode(&skipped) != nil {
			return order
		}
	}
	return order
}
