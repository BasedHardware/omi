package developer

import (
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type projection func(Document) Document

func fields(row Document, keys ...string) Document {
	out := make(Document, len(keys))
	for _, key := range keys {
		out[key] = row[key]
	}
	return out
}

func projected(rows []Document, project projection) []Document {
	out := make([]Document, 0, len(rows))
	for _, row := range rows {
		if public := project(row); public != nil {
			out = append(out, public)
		}
	}
	return out
}

func hasID(row Document) bool {
	id, ok := row["id"].(string)
	return ok && id != ""
}

func actionItem(row Document) Document {
	if !hasID(row) || row["is_locked"] == true {
		return nil
	}
	if _, ok := row["description"].(string); !ok {
		return nil
	}
	if _, ok := row["completed"].(bool); !ok {
		return nil
	}
	return fields(row, "id", "description", "completed", "completed_at", "conversation_id", "created_at", "due_at", "updated_at")
}

func memory(row Document) Document {
	if !hasID(row) || row["is_locked"] == true {
		return nil
	}
	out := fields(row, "id", "content", "category", "created_at", "edited", "manually_added", "reviewed", "scoring",
		"tags", "updated_at", "user_review", "visibility")
	for key, value := range (Document{
		"content": "", "category": "interesting", "edited": false, "manually_added": false, "reviewed": false,
		"tags": []any{}, "visibility": "private",
	}) {
		if _, found := row[key]; !found {
			out[key] = value
		}
	}
	return out
}

func folder(row Document) Document {
	if !hasID(row) || row["name"] == nil || row["color"] == nil || row["icon"] == nil ||
		row["created_at"] == nil || row["updated_at"] == nil {
		return nil
	}
	out := fields(row, "id", "name", "description", "color", "icon", "created_at", "updated_at", "order",
		"is_default", "is_system", "conversation_count")
	for key, value := range (Document{"order": 0, "is_default": false, "is_system": false, "conversation_count": 0}) {
		if _, found := row[key]; !found {
			out[key] = value
		}
	}
	return out
}

func hasTimeFields(row Document) bool {
	_, start := row["started_at"]
	_, end := row["finished_at"]
	return start && end
}

func conversation(row Document, includeText bool) Document {
	if !hasID(row) || row["is_locked"] == true || row["deleted"] == true ||
		row["created_at"] == nil || !hasTimeFields(row) {
		return nil
	}
	out := fields(row, "id", "created_at", "started_at", "finished_at", "folder_id", "folder_name",
		"language", "participants", "participants_included", "person_ids", "source")
	out["structured"] = structured(row["structured"])
	if value, ok := row["geolocation"].(map[string]any); ok {
		out["geolocation"] = fields(value, "latitude", "longitude", "altitude", "accuracy", "address", "capture_source",
			"captured_at", "google_place_id", "location_type")
	} else {
		out["geolocation"] = nil
	}
	out["transcript_included"] = includeText
	out["transcript_segments"] = nil
	if includeText && row["transcript_segments"] != nil {
		segments, valid := transcriptSegments(row)
		if !valid {
			return nil
		}
		out["transcript_segments"] = segments
	}
	return out
}

func segmentFields(seg Document) bool {
	for _, k := range []string{"id", "original_text", "speaker_name"} {
		if _, ok := seg[k].(string); !ok && seg[k] != nil {
			return false
		}
	}
	switch id := seg["speaker_id"].(type) {
	case nil, int64, int:
	case string:
		v, err := strconv.ParseInt(id, 10, 64)
		if err != nil {
			return false
		}
		seg["speaker_id"] = v
	default:
		return false
	}
	_, ok := seg["text"].(string)
	return ok
}

func transcriptSegments(row Document) ([]Document, bool) {
	list, ok := row["transcript_segments"].([]any)
	if !ok {
		return nil, false
	}
	segments := nested(row["transcript_segments"],
		"id", "text", "original_text", "start", "end", "speaker_id", "speaker_name")
	if len(list) != len(segments) {
		return nil, false
	}
	for _, seg := range segments {
		if seg["original_text"] == nil {
			delete(seg, "original_text")
		}
		if !segmentFields(seg) {
			return nil, false
		}
		for _, key := range []string{"start", "end"} {
			switch v := seg[key].(type) {
			case float64:
				seg[key] = apix.Float(v)
			case int64:
				seg[key] = apix.Float(v)
			default:
				return nil, false
			}
		}
	}
	return segments, true
}

func structured(raw any) Document {
	var row Document
	if stored, ok := raw.(map[string]any); ok {
		row = stored
	}
	out := fields(row, "title", "overview", "emoji", "category")
	if category, ok := out["category"].(string); !ok || !slices.Contains(conversationCategories(), category) {
		out["category"] = "other"
	}
	for key, fallback := range (Document{"title": "", "overview": "", "emoji": "🧠", "category": "other"}) {
		if _, ok := out[key].(string); !ok {
			out[key] = fallback
		}
	}
	out["action_items"] = nested(row["action_items"],
		"description", "completed", "completed_at", "conversation_id", "created_at", "due_at", "updated_at")
	out["events"] = nested(row["events"], "created", "description", "duration", "start", "title")
	defaults(out["action_items"], Document{"completed": false})
	defaults(out["events"], Document{"created": false, "description": "", "duration": 30})
	return out
}

func defaults(value any, values Document) {
	if rows, ok := value.([]Document); ok {
		for _, item := range rows {
			for name, fallback := range values {
				if item[name] == nil {
					item[name] = fallback
				}
			}
		}
	}
}

func nested(raw any, keys ...string) []Document {
	result := []Document{}
	switch rows := raw.(type) {
	case []Document:
		for _, row := range rows {
			result = append(result, fields(row, keys...))
		}
	case []any:
		for _, value := range rows {
			if row, ok := value.(map[string]any); ok {
				result = append(result, fields(row, keys...))
			}
		}
	}
	return result
}

func goal(row Document) Document {
	if !hasID(row) {
		return nil
	}
	out := fields(row, "id", "goal_id", "title", "desired_outcome", "why_it_matters", "success_criteria", "status", "focus_rank",
		"source", "metric", "goal_type", "target_value", "current_value", "min_value", "max_value", "unit", "is_active", "created_at",
		"updated_at", "horizon_at")
	if metric, ok := row["metric"].(map[string]any); ok {
		out["metric"] = goalNumbers(fields(metric, "type", "target", "current", "min", "max", "unit"), "target", "current", "min", "max")
	}
	return goalNumbers(out, "target_value", "current_value", "min_value", "max_value")
}

func goalNumbers(row Document, names ...string) Document {
	for _, k := range names {
		if v, ok := row[k].(float64); ok {
			row[k] = apix.Float(v)
		}
	}
	return row
}

func history(row Document) Document {
	return goalNumbers(fields(row, "date", "recorded_at", "value"), "value")
}
