package batchconv

import "slices"

const quietRepair = "v3_quiet_repair"

// announceNewWords takes the quiet mark off a conversation whose text a write changes. The Python backend
// sets it when held words come days late, so that nobody is told about an old talk. New words owe their
// tasks. The v3 builder decides for recordings and their cards.
func announceNewWords(fields, stored map[string]any, before, after []any) {
	if stored[quietRepair] != true || stored["recording"] == true || stored["v3_derived"] == true {
		return
	}
	if !slices.EqualFunc(before, after, func(a, b any) bool {
		return value[string](asMap(a), "text") == value[string](asMap(b), "text")
	}) {
		fields[quietRepair] = false
	}
}
