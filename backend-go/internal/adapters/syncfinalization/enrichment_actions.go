package syncfinalization

import (
	"context"
	"encoding/json"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ValidateActions implements the ordinary notes-actions projection. Invalid
// elements are dropped independently and counted. A reminder tag never costs the
// task: without task capture it stays on the item for the saver to read.
func (n TextNotes) ValidateActions(ctx context.Context, g queue.Guarded, claim finalization.Claim, row finalization.Conversation, raw []json.RawMessage) ([]map[string]any, error) {
	if err := n.check(ctx, g, claim, row); err != nil {
		return nil, err
	}
	if len(raw) > 64 {
		return nil, finalization.ErrInvalid
	}
	e, turns, ids, err := n.resolve(row.Transcript)
	if err != nil {
		return nil, err
	}
	if _, err = e.plan(); err != nil {
		return nil, err
	}
	now := n.Clock.Now().UTC().Truncate(time.Microsecond)
	said := n.spokenClock(turns, now)
	items := make([]map[string]any, 0, len(raw))
	for _, b := range raw {
		var fields map[string]any
		if json.Unmarshal(b, &fields) != nil {
			said.counted(DroppedMalformed)
			continue
		}
		item := validateAction(fields, ids, said)
		if item == nil {
			said.counted(DroppedMalformed)
			continue
		}
		if item["reminder_intent"] != nil && e.taskCapture && !e.reminders.prepare(item, said) {
			said.counted(DroppedNotReminder)
			continue
		}
		items = append(items, item)
	}
	if err := n.check(ctx, g, claim, row); err != nil {
		return nil, err
	}
	return items, nil
}

// Rebuild the persisted fields explicitly. The model cannot supply completion
// state, timestamps, or identities, even when they are valid JSON.
func validateAction(f map[string]any, ids map[string]bool, said spokenClock) map[string]any {
	description, ok := f["description"].(string)
	if !ok {
		return nil
	}
	item := map[string]any{"description": description, "completed": false, "created_at": said.now, "updated_at": nil,
		"completed_at": nil, "conversation_id": nil, "due": nil, "due_at": nil, "reminder_origin": nil, "reminder_intent": reminderIntent(f["reminder_intent"], said)}
	for _, key := range []string{"context", "owner_name", "target_task_id"} {
		if _, valid := f[key].(string); !valid && f[key] != nil {
			return nil
		}
		item[key] = f[key]
	}
	for _, key := range []string{"capture_confidence", "ownership_confidence"} {
		item[key], ok = confidence(f[key])
		if !ok {
			return nil
		}
	}
	item["concrete_deliverable"], ok = actionBool(f["concrete_deliverable"])
	if !ok {
		return nil
	}
	cited, ok := actionIDs(f, ids)
	if !ok {
		return nil
	}
	item["source_segment_ids"] = cited
	// An odd date costs the date at most, never the task.
	token := as[string](f["due_at"])
	words := as[string](f["due_words"])
	if due := said.resolve(token, words, cited); due != nil {
		item["due"], item["due_at"] = due, due["instant"]
	}
	item["capture_kind"] = literal(f["capture_kind"], "explicit_command", "clear_commitment", "direct_request", "inferred_next_step")
	item["due_certainty"] = literal(f["due_certainty"], "confirmed", "tentative")
	item["candidate_action"] = literal(f["candidate_action"], "create", "update", "complete")
	item["capture_owner"] = literal(f["capture_owner"], "user", "other", "unknown")
	if name, valid := f["capture_owner"].(string); valid && item["capture_owner"] == nil && strings.TrimSpace(name) != "" {
		item["capture_owner"] = "other"
		if item["owner_name"] == nil || item["owner_name"] == "" {
			item["owner_name"] = strings.TrimSpace(name)
		}
	}
	return item
}

func literal(value any, allowed ...string) any {
	s, valid := value.(string)
	if !valid {
		return nil
	}
	s = strings.ToLower(strings.TrimSpace(s))
	if slices.Contains(allowed, s) {
		return s
	}
	return nil
}

func confidence(value any) (any, bool) {
	switch v := value.(type) {
	case nil:
		return nil, true
	case float64:
		return v, v >= 0 && v <= 1
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		return f, err == nil && f >= 0 && f <= 1
	case bool:
		if v {
			return 1.0, true
		}
		return 0.0, true
	}
	return nil, false
}

func actionBool(v any) (any, bool) {
	switch v {
	case nil, true, false:
		return v, true
	case float64(0):
		return false, true
	case float64(1):
		return true, true
	}
	s, valid := v.(string)
	if !valid {
		return nil, false
	}
	switch strings.ToLower(s) {
	case "1", "on", "true", "t", "yes", "y":
		return true, true
	case "0", "off", "false", "f", "no", "n":
		return false, true
	}
	return nil, false
}

func actionIDs(fields map[string]any, ids map[string]bool) ([]string, bool) {
	value, present := fields["source_segment_ids"]
	values, ok := value.([]any)
	if present && !ok {
		return nil, false
	}
	result := []string{}
	seen := map[string]bool{}
	for _, v := range values {
		id, valid := v.(string)
		if !valid {
			return nil, false
		}
		if ids[id] && !seen[id] {
			result = append(result, id)
			seen[id] = true
		}
	}
	return result, true
}

// reminderIntent keeps a usable tag. A misspelled one costs the tag, never the task.
func reminderIntent(value any, said spokenClock) any {
	if value == nil {
		return nil
	}
	fields := as[map[string]any](value)
	kind := as[string](fields["kind"])
	if !slices.Contains([]string{"explicit_reminder", "quoted", "hypothetical", "current_session", "status", "waiting_on"}, kind) {
		said.counted(ChangedReminder)
		return nil
	}
	intent := map[string]any{"kind": kind, "due_expression": nil}
	if words, ok := fields["due_expression"].(string); ok && utf8.RuneCountInString(words) <= 512 {
		intent["due_expression"] = words
	}
	return intent
}

func parseDue(s string, zone *time.Location) time.Time {
	s = strings.Replace(s, " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00"} {
		if dt, err := time.Parse(layout, s); err == nil {
			return dt
		}
	}
	for _, layout := range []string{"2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		dt, err := time.Parse(layout, s)
		if err != nil {
			continue
		}
		return wallTime(dt, zone)
	}
	return time.Time{}
}

// wallTime reads a wall clock in zone. ZoneInfo.replace defaults to fold=0 on an
// overlap or gap: try the previous offset first, then the one after the transition.
func wallTime(dt time.Time, zone *time.Location) time.Time {
	_, before := dt.Add(-24 * time.Hour).In(zone).Zone()
	candidate := dt.Add(-time.Duration(before) * time.Second)
	_, actual := candidate.In(zone).Zone()
	if actual == before {
		return candidate
	}
	adjusted := dt.Add(-time.Duration(actual) * time.Second)
	if _, offset := adjusted.In(zone).Zone(); offset != actual {
		return candidate
	}
	return adjusted
}
