package rules

import (
	"bytes"
	"encoding/json"
)

type languageReceipt struct {
	language, route               string
	words, letters, incompatible  int
	latin, cyrillic, greek, other int
}

// decodeLanguageReceipt ports the closed observation shape and script counts
// (language_receipt.py:8–13,23–26,99–133). Decoding also makes JSON key order
// immaterial for B11 replay.
func decodeLanguageReceipt(raw []byte) (languageReceipt, bool) {
	var out languageReceipt
	if absentLanguageReceipt(raw) {
		return out, true
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil || len(fields) != 7 {
		return out, false
	}
	if version, ok := boundedReceiptCount(fields["version"]); !ok || version != 1 {
		return out, false
	}
	if err := json.Unmarshal(fields["language"], &out.language); err != nil ||
		(!isParakeetLanguage(out.language) && out.language != "und" && out.language != "unsupported") {
		return out, false
	}
	if err := json.Unmarshal(fields["route"], &out.route); err != nil || !validLanguageReceiptRoute(out.route) {
		return out, false
	}
	var ok bool
	if out.words, ok = boundedReceiptCount(fields["word_count"]); !ok {
		return out, false
	}
	if out.letters, ok = boundedReceiptCount(fields["letters"]); !ok {
		return out, false
	}
	if !decodeScriptCounts(fields["scripts"], &out) {
		return out, false
	}
	if out.language == "und" || out.language == "unsupported" {
		return out, string(fields["incompatible_letters"]) == "null"
	}
	expected := out.latin
	switch out.language {
	case "bg", "ru", "uk":
		expected = out.cyrillic
	case "el":
		expected = out.greek
	}
	out.incompatible, ok = boundedReceiptCount(fields["incompatible_letters"])
	return out, ok && out.incompatible == out.letters-expected
}

func absentLanguageReceipt(raw []byte) bool {
	return len(raw) == 0 || bytes.Equal(bytes.TrimSpace(raw), []byte("null"))
}

func validLanguageReceiptRoute(route string) bool {
	switch route {
	case "parakeet", "modulate", "soniox", "live_record", "multilingual_recovery", "none", "other":
		return true
	default:
		return false
	}
}

func decodeScriptCounts(raw json.RawMessage, out *languageReceipt) bool {
	var counts map[string]json.RawMessage
	if err := json.Unmarshal(raw, &counts); err != nil || len(counts) != 4 {
		return false
	}
	for script, count := range map[string]*int{
		"latin": &out.latin, "cyrillic": &out.cyrillic, "greek": &out.greek, "other": &out.other,
	} {
		value, ok := boundedReceiptCount(counts[script])
		if !ok {
			return false
		}
		*count = value
	}
	return out.latin+out.cyrillic+out.greek+out.other == out.letters
}

func boundedReceiptCount(raw json.RawMessage) (int, bool) {
	var count *int
	if err := json.Unmarshal(raw, &count); err != nil || count == nil {
		return 0, false
	}
	return *count, *count >= 0 && *count <= 100_000_000
}
