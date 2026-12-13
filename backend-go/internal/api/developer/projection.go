package developer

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

func conversation(row Document, includeText bool) Document {
	if !hasID(row) || row["is_locked"] == true || row["deleted"] == true ||
		row["created_at"] == nil || row["started_at"] == nil || row["finished_at"] == nil {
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
	out["transcript_segments"] = []Document{}
	if includeText {
		out["transcript_segments"] = nested(row["transcript_segments"],
			"id", "text", "original_text", "start", "end", "speaker_id", "speaker_name")
	}
	return out
}

func structured(raw any) Document {
	var row Document
	if stored, ok := raw.(map[string]any); ok {
		row = stored
	}
	out := fields(row, "title", "overview", "emoji", "category")
	for key, fallback := range (Document{"title": "", "overview": "", "emoji": "🧠", "category": "other"}) {
		if _, ok := out[key].(string); !ok {
			out[key] = fallback
		}
	}
	out["action_items"] = nested(row["action_items"],
		"description", "id", "completed", "completed_at", "conversation_id", "created_at", "due_at", "updated_at")
	out["events"] = nested(row["events"], "created", "description", "duration", "start", "title")
	return out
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
		out["metric"] = fields(metric, "type", "target", "current", "min", "max", "unit")
	}
	return out
}

func history(row Document) Document { return fields(row, "date", "recorded_at", "value") }
