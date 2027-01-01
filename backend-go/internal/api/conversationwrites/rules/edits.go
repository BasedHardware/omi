// Package rules contains the decisions shared by conversation edit routes.
package rules

import (
	"errors"
	"maps"
	"strings"
	"time"
	"unicode"
)

// Refusals evaluated from the transaction snapshot.
var (
	ErrMissing      = errors.New("conversation not found")
	ErrLocked       = errors.New("conversation locked")
	ErrDeferred     = errors.New("conversation processing deferred")
	ErrAppMissing   = errors.New("app summary not found")
	ErrAppAmbiguous = errors.New("app summary ambiguous")
)

// Valid checks existence and custody before billing state.
func Valid(row map[string]any, exists bool, owner string) error {
	if uid := row["owner_uid"]; uid != nil && uid != "" && uid != owner {
		return ErrMissing
	}
	if !exists || truthy(row["deleted"]) || truthy(row["recording"]) || row["status"] == "recording" {
		return ErrMissing
	}
	if !truthy(row["is_locked"]) {
		return nil
	}
	if truthy(row["processing_deferred"]) {
		return ErrDeferred
	}
	return ErrLocked
}

// Firestore legacy flags follow Python truth testing, including numeric flags.
func truthy(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case int64:
		return v != 0
	case float64:
		return v != 0
	case string:
		return v != ""
	case []any:
		return len(v) > 0
	case map[string]any:
		return len(v) > 0
	default:
		return true
	}
}

// Title returns the stored title override patch.
func Title(title string) map[string]any {
	return map[string]any{"structured.title": title, "user_title": title, "summary_due_at": nil}
}

// Starred returns the stored star patch.
func Starred(starred bool) map[string]any {
	return map[string]any{"starred": starred}
}

// Visibility reports whether the wire value is supported.
func Visibility(value string) bool {
	return value == "private" || value == "shared" || value == "public"
}

// Overview returns the summary fields and any native visibility clearing. The user's own
// words are marked so later processing keeps them; clearing the text hands it back to Omi.
func Overview(row map[string]any, content string, now time.Time) map[string]any {
	patch := map[string]any{"structured.overview": content, "updated_at": now}
	if strings.TrimFunc(content, func(r rune) bool { return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f) }) != "" {
		patch["user_overview"] = content
		patch["summary_due_at"] = nil
		return patch
	}
	patch["user_overview"] = nil
	if truthy(row["v3_native_manual_notes_visibility"]) {
		patch["v3_native_manual_notes_visibility"] = nil
		patch["v3_notes_written"] = false
		patch["summary_covers_through"] = nil
	}
	return patch
}

// AppSummary selects a unique app and returns its replacement array.
func AppSummary(results []any, appID, content string) ([]any, error) {
	index := -1
	var target map[string]any
	for i, value := range results {
		entry, ok := value.(map[string]any)
		if ok && entry["app_id"] == appID {
			if index >= 0 {
				return nil, ErrAppAmbiguous
			}
			index, target = i, entry
		}
	}
	if index < 0 {
		return nil, ErrAppMissing
	}
	updated := append([]any(nil), results...)
	entry := maps.Clone(target)
	entry["content"] = content
	updated[index] = entry
	return updated, nil
}

// Events fills Python model defaults and applies indices in request order.
// Validate the complete array before replacing it, preserving unrelated fields.
func Events(events []any, indices []int, values []bool) ([]map[string]any, error) {
	if len(indices) != len(values) {
		return nil, errors.New("mismatched event arrays")
	}
	updated := make([]map[string]any, len(events))
	for i, raw := range events {
		event, ok := raw.(map[string]any)
		if !ok {
			return nil, errors.New("invalid conversation event")
		}
		entry := map[string]any{"description": "", "duration": int64(30), "created": false}
		maps.Copy(entry, event)
		updated[i] = entry
	}
	for i, index := range indices {
		if index >= 0 && index < len(events) {
			updated[index]["created"] = values[i]
		}
	}
	return updated, nil
}
