// Package rules contains the decisions shared by conversation edit routes.
package rules

import (
	"errors"
	"maps"
	"strings"
	"time"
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
func Valid(row map[string]any, exists, tombstoned bool) error {
	if !exists || tombstoned || row["deleted"] == true || row["recording"] == true || row["status"] == "recording" {
		return ErrMissing
	}
	if row["is_locked"] != true {
		return nil
	}
	if row["processing_deferred"] == true {
		return ErrDeferred
	}
	return ErrLocked
}

// RevisionMatches is the wire comparison. A write precondition uses the full server version.
func RevisionMatches(base, current time.Time) bool {
	return base.Truncate(time.Microsecond).Equal(current.Truncate(time.Microsecond))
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

// Overview returns the summary fields and any native visibility clearing.
func Overview(row map[string]any, content string, now time.Time) map[string]any {
	patch := map[string]any{"structured.overview": content, "updated_at": now}
	native, ok := row["v3_native_manual_notes_visibility"].(string)
	if strings.TrimSpace(content) == "" && ok && native != "" {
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

// Events updates valid indices in request order.
func Events(events []any, indices []int, values []bool) []any {
	updated := append([]any{}, events...)
	for i, index := range indices {
		if index >= 0 && index < len(events) {
			if event, ok := updated[index].(map[string]any); ok {
				entry := maps.Clone(event)
				entry["created"] = values[i]
				updated[index] = entry
			}
		}
	}
	return updated
}
