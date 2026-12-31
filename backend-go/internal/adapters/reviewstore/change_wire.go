package reviewstore

import (
	"bytes"
	"encoding/json"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func (s *ChangesStore) decodeJournal(uid string, row map[string]any) (map[string]any, error) {
	for _, name := range []string{"item", "source", "change", "edits", "before", "memory_edit", "memory_hygiene", "summary", "transcript_overlay"} {
		envelope, encrypted := asObject(row[name])["review_encrypted_v1"]
		if !encrypted {
			continue
		}
		ciphertext, ok := envelope.(string)
		if !ok {
			return nil, review.MalformedProjection()
		}
		plain, err := s.codec.Open(uid, ciphertext)
		if err != nil || !json.Valid(plain) {
			return nil, review.MalformedProjection()
		}
		decoder := json.NewDecoder(bytes.NewReader(plain))
		decoder.UseNumber()
		value, err := decodeJournalJSON(decoder)
		if err != nil {
			return nil, review.MalformedProjection()
		}
		row[name] = value
	}
	return row, nil
}

type orderedFields struct {
	values map[string]any
	keys   []string
}

func (o orderedFields) MarshalJSON() ([]byte, error) { return json.Marshal(o.values) }

// Keep object order for the first/last memory labels and decode datetime markers.
func decodeJournalJSON(d *json.Decoder) (any, error) {
	token, err := d.Token()
	if err != nil {
		return nil, err
	}
	switch token {
	case json.Delim('{'):
		return decodeJournalObject(d)
	case json.Delim('['):
		list := []any{}
		for d.More() {
			value, err := decodeJournalJSON(d)
			if err != nil {
				return nil, err
			}
			list = append(list, value)
		}
		_, err := d.Token()
		return list, err
	default:
		return token, nil
	}
}

func decodeJournalObject(d *json.Decoder) (any, error) {
	obj := orderedFields{values: map[string]any{}}
	for d.More() {
		if err := decodeJournalField(d, &obj); err != nil {
			return nil, err
		}
	}
	if _, err := d.Token(); err != nil {
		return nil, err
	}
	if date, exists := obj.values["__review_datetime__"]; exists && len(obj.values) == 1 {
		formatted, ok := wireDate(date, false)
		if !ok {
			return nil, review.MalformedProjection()
		}
		return formatted, nil
	}
	return obj, nil
}

func decodeJournalField(d *json.Decoder, obj *orderedFields) error {
	raw, err := d.Token()
	if err != nil {
		return err
	}
	key, ok := raw.(string)
	if !ok {
		return review.MalformedProjection()
	}
	value, err := decodeJournalJSON(d)
	if err != nil {
		return err
	}
	if _, exists := obj.values[key]; !exists {
		obj.keys = append(obj.keys, key)
	}
	obj.values[key] = value
	return nil
}

func asObject(value any) map[string]any {
	switch raw := value.(type) {
	case map[string]any:
		return raw
	case orderedFields:
		return raw.values
	default:
		return nil
	}
}

func objectValues(value any) []any {
	fields := asObject(value)
	keys := slices.Sorted(maps.Keys(fields))
	if ordered, ok := value.(orderedFields); ok {
		keys = ordered.keys
	}
	values := make([]any, 0, len(keys))
	for _, key := range keys {
		values = append(values, fields[key])
	}
	return values
}

func list(value any) []any {
	if out, ok := value.([]any); ok {
		return out
	}
	return nil
}

func text(value any) string {
	if out, ok := value.(string); ok {
		return out
	}
	return ""
}

func truthy(value any) bool {
	if fields, ok := value.(orderedFields); ok {
		return len(fields.values) != 0
	}
	return pyvalue.WithNumber(value)
}

func wireDateUTC(value any) (string, bool) {
	return formatDate(value, true, true)
}

func wireDate(value any, assumeUTC bool) (string, bool) {
	return formatDate(value, assumeUTC, false)
}

func formatDate(value any, assumeUTC, normalize bool) (string, bool) {
	const base = "2006-01-02T15:04:05"
	var stamp time.Time
	aware := true
	switch v := value.(type) {
	case time.Time:
		stamp = v
	case string:
		v = strings.Replace(v, " ", "T", 1)
		var err error
		stamp, err = time.Parse(time.RFC3339Nano, v)
		if err != nil {
			aware = assumeUTC
			stamp, err = time.Parse(base, v)
			if err != nil {
				stamp, err = time.Parse(time.DateOnly, v)
				if err != nil {
					return "", false
				}
			}
		}
	default:
		return "", false
	}
	if normalize {
		stamp = stamp.UTC()
	}
	layout := base
	if stamp.Nanosecond()/1000 != 0 {
		layout += ".000000"
	}
	if aware {
		layout += "Z07:00"
	}
	return stamp.Format(layout), true
}

func projectChange(row map[string]any, withDiff bool) (review.Change, error) {
	raw := asObject(row["change"])
	created, dateOK := wireDate(raw["created_at"], false)
	_, idOK := raw["change_id"].(string)
	_, titleOK := raw["title"].(string)
	if !dateOK || !idOK || !titleOK || !validChangeKind(text(raw["kind"])) {
		return review.Change{}, review.MalformedProjection()
	}
	normalized := maps.Clone(raw)
	normalized["created_at"] = created
	if context := asObject(raw["context"]); context != nil {
		normalized["context"] = maps.Clone(context)
		if value := context["conversation_date"]; value != nil {
			date, ok := wireDate(value, false)
			if !ok {
				return review.Change{}, review.MalformedProjection()
			}
			asObject(normalized["context"])["conversation_date"] = date
		}
	}
	buf, err := json.Marshal(normalized)
	if err != nil {
		return review.Change{}, review.MalformedProjection()
	}
	change := review.Change{Refs: []review.ChangeRef{}}
	if err := json.Unmarshal(buf, &change); err != nil || !validChange(change, normalized) {
		return review.Change{}, review.MalformedProjection()
	}
	if withDiff {
		if diff := extractChangeDiff(row, raw); diff != nil {
			change.Diff = diff
		}
	}
	return change, nil
}

func validChangeKind(kind string) bool {
	switch kind {
	case "rename", "merge_memories", "update_person", "label_speaker", "title_conversation", "close_task", "other":
		return true
	default:
		return false
	}
}

func validChange(change review.Change, raw map[string]any) bool {
	if change.Refs == nil || !bounded(change.EditKind, 64) || !bounded(change.Before, 4000) || !bounded(change.After, 4000) {
		return false
	}
	for _, ref := range list(raw["refs"]) {
		o := asObject(ref)
		_, idOK := o["id"].(string)
		_, labelOK := o["label"].(string)
		switch text(o["type"]) {
		case "person", "organization", "project", "conversation", "memory", "task":
			if !idOK || !labelOK {
				return false
			}
		default:
			return false
		}
	}
	if change.Diff != nil && !validStoredDiff(change.Diff) {
		return false
	}
	return change.Context == nil || validChangeContext(change.Context, asObject(raw["context"]))
}

func validChangeContext(context *review.ChangeContext, raw map[string]any) bool {
	_, titleOK := raw["conversation_title"].(string)
	if !titleOK || raw["main_index"] == nil || context.MainIndex < 0 || context.MainIndex > 2 ||
		len(context.Segments) < 1 || len(context.Segments) > 3 ||
		(context.QuoteStart != nil && *context.QuoteStart < 0) || (context.QuoteEnd != nil && *context.QuoteEnd < 0) {
		return false
	}
	for _, segment := range list(raw["segments"]) {
		if _, ok := asObject(segment)["text"].(string); !ok {
			return false
		}
	}
	return true
}

func validStoredDiff(diff *review.ChangeDiff) bool {
	if diff.SourceStartedAt != nil {
		date, ok := wireDate(*diff.SourceStartedAt, false)
		if !ok {
			return false
		}
		diff.SourceStartedAt = &date
	}
	return bounded(diff.TargetLabel, 180) && bounded(diff.Field, 64) &&
		bounded(diff.Before, 500) && bounded(diff.After, 500) &&
		bounded(diff.ContextBefore, 120) && bounded(diff.ContextAfter, 120) &&
		bounded(diff.SourceTitle, 200) && bounded(diff.GroupKey, 128) &&
		(diff.Occurrences == nil || (*diff.Occurrences >= 0 && *diff.Occurrences <= 10000))
}

func bounded(value *string, limit int) bool {
	return value == nil || utf8.RuneCountInString(*value) <= limit
}
