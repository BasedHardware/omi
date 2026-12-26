package rules

import "strings"

// A release body carries its machine-readable metadata in one HTML comment:
//
//	<!-- KEY_VALUE_START
//	release_firmware_version: 3.0.15
//	KEY_VALUE_END -->
const (
	kvStart = "<!-- KEY_VALUE_START"
	kvEnd   = "KEY_VALUE_END -->"
)

// The two keys whose value is a list.
const (
	keySteps     = "ota_update_steps"
	keyChangelog = "changelog"
)

// KeyValues is the metadata block of one release body. A key is either text or, for
// ota_update_steps and changelog, a list; the two are kept apart so a reader says which it
// expects.
type KeyValues struct {
	text         map[string]string
	Steps        []string
	HasSteps     bool
	Changelog    []string
	HasChangelog bool
}

// Text returns a text key's value.
func (kv KeyValues) Text(key string) (string, bool) {
	value, ok := kv.text[key]
	return value, ok
}

// TextOr returns a text key's value, or fallback when the key is absent.
func (kv KeyValues) TextOr(key, fallback string) string {
	if value, ok := kv.text[key]; ok {
		return value
	}
	return fallback
}

// Has reports whether the block names key at all.
func (kv KeyValues) Has(key string) bool {
	switch key {
	case keySteps:
		return kv.HasSteps
	case keyChangelog:
		return kv.HasChangelog
	}
	_, ok := kv.text[key]
	return ok
}

// keyValueBlocks returns the trimmed content of every metadata block in body, in order.
func keyValueBlocks(body string) []string {
	var blocks []string
	for {
		start := strings.Index(body, kvStart)
		if start < 0 {
			return blocks
		}
		body = body[start+len(kvStart):]
		end := strings.Index(body, kvEnd)
		if end < 0 {
			return blocks
		}
		blocks = append(blocks, trimPy(body[:end]))
		body = body[end+len(kvEnd):]
	}
}

// ParseKeyValues reads the first metadata block of a release body. It is deliberately as
// lenient as the Python parser it replaces: lines split on "\n" only, a line without a colon
// is ignored, and a repeated key keeps its last value.
func ParseKeyValues(body string) KeyValues {
	kv := KeyValues{text: map[string]string{}}
	blocks := keyValueBlocks(body)
	if len(blocks) == 0 {
		return kv
	}
	for line := range strings.SplitSeq(blocks[0], "\n") {
		key, value, found := strings.Cut(trimPy(line), ":")
		if !found {
			continue
		}
		key, value = trimPy(key), trimPy(value)
		switch key {
		case keySteps:
			kv.Steps, kv.HasSteps = splitList(value, ","), true
		case keyChangelog:
			kv.Changelog, kv.HasChangelog = splitList(value, "|"), true
		default:
			kv.text[key] = value
		}
	}
	return kv
}

// splitList splits on sep and keeps the trimmed, non-empty items. It never returns nil, so a
// present-but-empty list stays distinguishable from an absent key in JSON.
func splitList(value, sep string) []string {
	items := []string{}
	for item := range strings.SplitSeq(value, sep) {
		if item = trimPy(item); item != "" {
			items = append(items, item)
		}
	}
	return items
}
