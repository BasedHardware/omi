package conversationwrites

import "time"

// The mutation model returns stored timing, without the detail route's inferred span.
// Only project model fields. Nested Firestore maps can contain internal metadata.
func mutationFields(view, fields map[string]any) {
	for _, key := range []string{"created_at", "started_at", "finished_at", "arrival_at", "recorded_start", "recorded_end", "clock"} {
		view[key] = wireScalar(fields[key])
	}
	stored, ok := fields["structured"].(map[string]any)
	if !ok {
		return
	}
	note, ok := view["structured"].(map[string]any)
	if !ok {
		return
	}
	if gist, exists := stored["gist"]; exists {
		note["gist"] = wireScalar(gist)
	}
	for _, key := range []string{"events", "sections", "action_items"} {
		rows, ok := stored[key].([]any)
		if !ok {
			continue
		}
		items := make([]map[string]any, 0, len(rows))
		for _, value := range rows {
			if row, ok := value.(map[string]any); ok {
				items = append(items, noteItem(key, row))
			}
		}
		note[key] = items
	}
}

func wireScalar(value any) any {
	switch v := value.(type) {
	case time.Time:
		if v.Nanosecond() == 0 {
			return v.UTC().Format(time.RFC3339)
		}
		return v.UTC().Format("2006-01-02T15:04:05.000000Z")
	case string, int64, float64, bool:
		return v
	default:
		return nil
	}
}

func noteItem(kind string, row map[string]any) map[string]any {
	if kind == "events" {
		return modelFields(row, map[string]any{"title": nil, "description": "", "duration": 30, "start": nil, "created": false})
	}
	var out map[string]any
	if kind == "sections" {
		out = modelFields(row, map[string]any{"heading": nil, "body_markdown": nil})
		if value, exists := row["kind"]; exists {
			out["kind"] = wireScalar(value)
		}
	} else {
		out = modelFields(row, map[string]any{
			"description": nil, "completed": false, "created_at": nil, "updated_at": nil, "due_at": nil, "completed_at": nil,
			"conversation_id": nil, "capture_kind": nil, "capture_confidence": nil, "ownership_confidence": nil,
			"capture_owner": nil, "owner_name": nil, "context": nil, "due_certainty": nil, "concrete_deliverable": nil,
			"candidate_action": nil, "target_task_id": nil,
		})
		out["due"] = modelFields(row["due"], map[string]any{"kind": nil, "date": nil, "timezone": nil, "instant": nil, "expression": nil, "year_basis": nil, "reason": nil})
		out["reminder_intent"] = modelFields(row["reminder_intent"], map[string]any{"kind": nil, "due_expression": nil})
		out["reminder_origin"] = modelFields(row["reminder_origin"], map[string]any{"policy_revision": "explicit-reminders-v1", "input_revision": nil, "speaker_evidence_revision": nil, "source_at": nil, "extracted_at": nil, "review_reason": nil})
	}
	ids := []string{}
	if values, ok := row["source_segment_ids"].([]any); ok {
		for _, value := range values {
			if id, ok := value.(string); ok {
				ids = append(ids, id)
			}
		}
	}
	out["source_segment_ids"] = ids
	return out
}

func modelFields(value any, defaults map[string]any) map[string]any {
	row, ok := value.(map[string]any)
	if !ok {
		return nil
	}
	for key := range defaults {
		if v, exists := row[key]; exists {
			defaults[key] = wireScalar(v)
		}
	}
	return defaults
}
