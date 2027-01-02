package stagedtasks

import (
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func candidateString(d Document, key string, loc []any, maxLen int, stable bool) validation {
	raw, exists := d[key]
	if !exists {
		return nil
	}
	var issues validation
	if v, ok := raw.(string); ok {
		if !stable && (key == "version" || key == "expression" || key == "reason" || key == "recurrence_rule" || key == "timezone" || key == "date") && v == "" {
			return nil
		}
		issues.length("body", key, v, maxLen)
		if len(issues) == 0 && stable && !ValidStableID(v) {
			const pattern = "^[A-Za-z0-9][A-Za-z0-9._:-]*$"
			issues.add("body", key, "string_pattern_mismatch", "String should match pattern '"+pattern+"'", v)
			issues[0].Context = Document{"pattern": pattern}
		}
	} else {
		issues.add("body", key, "string_type", "Input should be a valid string", raw)
	}
	if len(issues) > 0 {
		issues[0].Loc = append(slices.Clone(loc), key)
	}
	return issues
}

func proposalValueError(loc []any, value any, message string) apix.Issue {
	return apix.Issue{Type: "value_error", Loc: loc, Msg: "Value error, " + message, Input: value, Context: Document{"error": Document{}}}
}

func proposalValues(d Document, loc []any) validation {
	var issues validation
	for _, key := range []string{"goal_id", "workstream_id"} {
		if d[key] != nil {
			issues = append(issues, candidateString(d, key, loc, 128, true)...)
		}
	}
	issues = append(issues, requiredField(d, loc, "evidence_refs")...)
	if raw, ok := d["evidence_refs"]; ok {
		issues = append(issues, proposalEvidence(raw, append(slices.Clone(loc), "evidence_refs"))...)
	}
	issues = append(issues, requiredField(d, loc, "source_surface")...)
	issues = append(issues, candidateString(d, "source_surface", loc, 64, false)...)
	if d["compatibility"] != nil {
		issues = append(issues, proposalMetadata(d["compatibility"], append(slices.Clone(loc), "compatibility"))...)
	}
	if raw := d["reminder_origin"]; raw != nil {
		issues = append(issues, proposalOrigin(raw, append(slices.Clone(loc), "reminder_origin"))...)
	}
	return issues
}

func modelIssue(loc []any, raw any) apix.Issue {
	return apix.Issue{Type: "model_attributes_type", Loc: loc, Input: raw, Msg: "Input should be a valid dictionary or object to extract fields from"}
}

func proposalExtras(d Document, loc []any, allowed ...string) validation {
	var issues validation
	for _, key := range slices.Sorted(maps.Keys(d)) {
		if !slices.Contains(allowed, key) {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: append(slices.Clone(loc), key), Msg: "Extra inputs are not permitted", Input: d[key]})
		}
	}
	return issues
}

func proposalMetadata(raw any, loc []any) validation {
	meta := nested(raw)
	if meta == nil {
		return validation{modelIssue(loc, raw)}
	}
	var issues validation
	for _, k := range []string{"metadata", "category"} {
		if _, ok := meta[k].(string); !ok && meta[k] != nil {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: append(slices.Clone(loc), k), Input: meta[k], Msg: "Input should be a valid string"})
		}
	}
	if raw := meta["relevance_score"]; raw != nil {
		n, kind := bodyInt(raw)
		var scores validation
		scores.boundedInt("body", "relevance_score", raw, n, kind, 0, 1000)
		if len(scores) > 0 {
			scores[0].Loc = append(slices.Clone(loc), "relevance_score")
			issues = append(issues, scores...)
		} else {
			meta["relevance_score"] = int64(n)
		}
	}
	return append(issues, proposalExtras(meta, loc, "metadata", "category", "relevance_score")...)
}

func proposalStream(raw any, loc []any) validation {
	d := nested(raw)
	if d == nil {
		return validation{modelIssue(loc, raw)}
	}
	var issues validation
	for _, k := range []string{"title", "objective", "anchor_task"} {
		v, ok := d[k]
		where := append(slices.Clone(loc), k)
		switch {
		case !ok:
			issues = append(issues, apix.Issue{Type: "missing", Loc: where, Input: d, Msg: "Field required"})
		case k == "title":
			issues = append(issues, candidateString(d, k, loc, 256, false)...)
		case k == "objective":
			issues = append(issues, candidateString(d, k, loc, 2048, false)...)
		case nested(v) == nil:
			issues = append(issues, modelIssue(where, v))
		default:
			issues = append(issues, proposalTask(nested(v), where, "create")...)
		}
	}
	return append(issues, proposalExtras(d, loc, "title", "objective", "anchor_task")...)
}

func evidenceFields(d Document, loc []any) validation {
	var issues validation
	issues = append(issues, requiredField(d, loc, "kind")...)
	issues = append(issues, taskEnum(d, loc, "kind", "conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external")...)
	issues = append(issues, requiredField(d, loc, "id")...)
	issues = append(issues, candidateString(d, "id", loc, 128, true)...)
	if d["version"] != nil {
		issues = append(issues, candidateString(d, "version", loc, 128, false)...)
	}
	issues = append(issues, requiredField(d, loc, "scope")...)
	issues = append(issues, taskEnum(d, loc, "scope", "canonical", "device_local")...)
	if d["device_id"] != nil {
		issues = append(issues, candidateString(d, "device_id", loc, 128, true)...)
	}
	issues = append(issues, evidenceSource(d, loc)...)
	for _, k := range []string{"start_seconds", "end_seconds"} {
		if d[k] != nil {
			issues = append(issues, proposalNumber(d, k, d[k], loc, false)...)
		}
	}
	return append(issues, proposalExtras(d, loc, "kind", "id", "version", "scope", "device_id", "excerpt_hash", "transcript_segment_ids", "start_seconds", "end_seconds")...)
}

func evidenceRange(d Document) bool {
	start, a := d["start_seconds"].(float64)
	end, b := d["end_seconds"].(float64)
	return a && b && end < start
}

func proposalEvidence(raw any, loc []any) validation {
	refs, ok := raw.([]any)
	if !ok {
		return validation{{Type: "list_type", Loc: loc, Msg: "Input should be a valid list", Input: raw}}
	}
	if len(refs) == 0 {
		return validation{{Type: "too_short", Loc: loc, Msg: "List should have at least 1 item after validation, not 0", Input: raw, Context: Document{"field_type": "List", "min_length": 1, "actual_length": 0}}}
	}
	var issues validation
	for i, ref := range refs {
		d := nested(ref)
		where := append(slices.Clone(loc), i)
		if d == nil {
			issues = append(issues, modelIssue(where, ref))
			continue
		}
		if errs := evidenceFields(d, where); len(errs) > 0 {
			issues = append(issues, errs...)
			continue
		}
		var msg string
		switch {
		case d["scope"] == "device_local" && d["device_id"] == nil:
			msg = "device_local evidence requires device_id"
		case d["scope"] == "canonical" && d["device_id"] != nil:
			msg = "canonical evidence cannot carry device_id"
		case d["kind"] == "local_screen" && d["scope"] != "device_local":
			msg = "local_screen evidence must be device_local"
		case evidenceRange(d):
			msg = "end_seconds must be greater than or equal to start_seconds"
		}
		if msg != "" {
			issues = append(issues, proposalValueError(append(slices.Clone(loc), i), ref, msg))
		}
	}
	return issues
}

func proposalAction(d, change Document, loc []any) validation {
	action := text(d["proposed_action"])
	status := map[string]string{"complete": "completed", "cancel": "cancelled", "supersede": "superseded"}[action]
	if status != "" && change["status"] != status {
		return validation{proposalValueError(loc, d, action+" Candidate requires status="+status)}
	}
	if action == "supersede" && change["superseded_by"] == nil {
		return validation{proposalValueError(loc, d, "supersede Candidate requires superseded_by")}
	}
	return nil
}

func proposalTask(change Document, loc []any, action string) validation {
	var issues validation
	allowed := []string{"description", "owner", "due", "due_at", "due_confidence", "priority", "recurrence_rule", "recurrence_parent_id"}
	if action != "create" {
		if len(change) == 0 {
			return validation{proposalValueError(loc, change, "task change requires at least one field")}
		}
		allowed = append(allowed, "status", "superseded_by")
	} else if _, present := change["description"]; !present {
		issues = append(issues, apix.Issue{Type: "missing", Loc: append(slices.Clone(loc), "description"), Msg: "Field required", Input: change})
	}
	if action == "create" || change["description"] != nil {
		issues = append(issues, candidateString(change, "description", loc, 4096, false)...)
	}
	if action != "create" {
		issues = append(issues, taskEnum(change, loc, "status", "active", "completed", "cancelled", "superseded")...)
	}
	if action == "create" || change["owner"] != nil {
		issues = append(issues, taskEnum(change, loc, "owner", "user", "other", "unknown")...)
	}
	if raw := change["due"]; raw != nil {
		issues = append(issues, proposalDue(raw, append(slices.Clone(loc), "due"))...)
	}
	if change["due_at"] != nil {
		issues = append(issues, proposalTime(change, loc, "due_at")...)
	}
	if raw := change["due_confidence"]; raw != nil {
		issues = append(issues, proposalNumber(change, "due_confidence", raw, loc, true)...)
	}
	issues = append(issues, taskEnum(change, loc, "priority", "high", "medium", "low")...)
	for _, k := range []string{"recurrence_rule", "recurrence_parent_id", "superseded_by"} {
		if change[k] != nil && slices.Contains(allowed, k) {
			issues = append(issues, candidateString(change, k, loc, 128, k != "recurrence_rule")...)
		}
	}
	issues = append(issues, proposalExtras(change, loc, allowed...)...)
	if len(issues) == 0 {
		return reconcileDue(change, loc)
	}
	return issues
}

func taskEnum(change Document, loc []any, key string, values ...string) validation {
	raw, present := change[key]
	if !present || raw == nil && key != "kind" && key != "scope" && key != "owner" || slices.Contains(values, text(raw)) {
		return nil
	}
	expected := "'" + strings.Join(values[:len(values)-1], "', '") + "' or '" + values[len(values)-1] + "'"
	issue := literalIssue(change, loc, key, expected)
	if key != "year_basis" && (key != "kind" || values[0] != "none") {
		issue.Type = "enum"
	}
	return validation{issue}
}

func evidenceSource(d Document, loc []any) validation {
	var issues validation
	if raw := d["excerpt_hash"]; raw != nil {
		const pattern = "^[a-f0-9]{64}$"
		v, ok := raw.(string)
		if !ok {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: append(slices.Clone(loc), "excerpt_hash"), Input: raw, Msg: "Input should be a valid string"})
		} else if len(v) != 64 || strings.Trim(v, "0123456789abcdef") != "" {
			issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: append(slices.Clone(loc), "excerpt_hash"), Input: raw, Msg: "String should match pattern '" + pattern + "'", Context: Document{"pattern": pattern}})
		}
	}
	if raw := d["transcript_segment_ids"]; raw != nil {
		ids, ok := raw.([]any)
		where := append(slices.Clone(loc), "transcript_segment_ids")
		if !ok {
			issues = append(issues, apix.Issue{Type: "list_type", Loc: where, Input: raw, Msg: "Input should be a valid list"})
		}
		for i, id := range ids {
			if errs := candidateString(Document{"id": id}, "id", where, 128, true); len(errs) > 0 {
				errs[0].Loc = append(slices.Clone(where), i)
				issues = append(issues, errs...)
			}
		}
	}
	return issues
}
