package syncfinalization

import (
	"context"
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ValidateActions rejects the whole projection on malformed actions so a
// partial list cannot replace stored tasks. Reminder policy still filters
// individual reminders after validation.
func (n TextNotes) ValidateActions(ctx context.Context, g queue.Guarded, claim finalization.Claim, row finalization.Conversation, raw []json.RawMessage) ([]map[string]any, error) {
	if err := n.check(ctx, g, claim, row); err != nil {
		return nil, err
	}
	if len(raw) > 64 {
		return nil, finalization.ErrInvalid
	}
	e, ids, err := n.resolve(row.Transcript)
	if err != nil {
		return nil, err
	}
	if _, err = e.plan(); err != nil {
		return nil, err
	}
	zone, err := time.LoadLocation(n.Timezone)
	if err != nil {
		return nil, finalization.ErrInvalid
	}
	now := n.Clock.Now().UTC().Truncate(time.Microsecond)
	items := make([]map[string]any, 0, len(raw))
	for _, b := range raw {
		var fields map[string]any
		if json.Unmarshal(b, &fields) != nil {
			return nil, finalization.ErrInvalid
		}
		if fields["reminder_intent"] != nil && !e.taskCapture {
			return nil, finalization.ErrInvalid
		}
		item := validateAction(fields, ids, zone, now)
		if item == nil {
			return nil, finalization.ErrInvalid
		}
		if fields["reminder_intent"] != nil && (e.reminders == nil || !e.reminders.prepare(item, fields, now)) {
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
func validateAction(f map[string]any, ids map[string]bool, zone *time.Location, now time.Time) map[string]any {
	description, ok := f["description"].(string)
	if !ok {
		return nil
	}
	item := map[string]any{"description": description, "completed": false, "created_at": now, "updated_at": nil,
		"completed_at": nil, "conversation_id": nil, "due": nil, "reminder_origin": nil, "reminder_intent": nil}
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
	item["source_segment_ids"], ok = actionIDs(f, ids)
	if !ok {
		return nil
	}
	item["due_at"], ok = actionDue(f["due_at"], zone, now)
	if !ok {
		return nil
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

func actionDue(value any, zone *time.Location, now time.Time) (any, bool) {
	if value == nil {
		return nil, true
	}
	var due time.Time
	switch v := value.(type) {
	case float64:
		if math.Abs(v) > 2e10 {
			v /= 1000
		}
		secs, frac := math.Modf(v)
		due = time.Unix(int64(secs), int64(math.Round(frac*1e6))*1000)
	case string:
		due = parseDue(v, zone)
	default:
		return nil, false
	}
	due = due.UTC().Truncate(time.Microsecond)
	if due.IsZero() || due.Year() < 1 || due.Year() > 9999 {
		return nil, false
	}
	if due.Before(now.Add(-24 * time.Hour)) {
		return nil, true
	}
	return due, true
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
		// ZoneInfo.replace defaults to fold=0 on an overlap or gap. Try the
		// previous offset first, then use the new offset after the transition.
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
	return time.Time{}
}
