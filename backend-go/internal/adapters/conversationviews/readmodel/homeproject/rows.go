package homeproject

// Historical projection, list redaction and the row predicates the Home step reads.

import "time"

// historical is historical_projection.project.
func (p *projector) historical(row map[string]any) {
	if row["processing_tier"] == "historical" && !present(row[keyStructured]) && !truthy(row["is_locked"]) &&
		!truthy(row["discarded"]) && p.cfg.historicalOpen {
		row["summary_on_open"] = true
	}
}

// redactForList is render.redact_conversation_for_list.
func (p *projector) redactForList(row map[string]any) {
	delete(row, "live_summary")
	delete(row, "v3_live_summary")
	delete(row, "v3_early_name")
	redactLegacyLiveRecap(row)
	p.stripMatchScores(row)
	omitNoteClaims(row)
	if !truthy(row["is_locked"]) {
		return
	}
	if value, ok := row[keyStructured]; ok {
		structured, ok := pyDict(value)
		if !ok {
			p.raise("locked_structured_not_dict")
			return
		}
		structured["action_items"] = []any{}
		structured["events"] = []any{}
		row[keyStructured] = structured
	}
	for _, key := range []string{
		"apps_results", "plugins_results", "suggested_summarization_apps", keyTranscripts, "match_snippets",
	} {
		row[key] = []any{}
	}
}

// redactLegacyLiveRecap is render.redact_legacy_live_recap_sections.
func redactLegacyLiveRecap(row map[string]any) {
	if !isTrue(row["v3_derived"]) || row[keyStatus] != "in_progress" || !truthy(row["summary_covers_through"]) ||
		isTrue(row["v3_notes_written"]) || truthy(row["notes_written_at"]) {
		return
	}
	structured, ok := asMap(row[keyStructured])
	if !ok {
		return
	}
	sections := asList(structured["sections"])
	for _, s := range sections {
		if section, ok := asMap(s); ok && truthy(section["body_markdown"]) {
			delete(structured, "sections")
			delete(structured, "note_claims")
			return
		}
	}
}

// stripMatchScores is render._strip_match_scores, with strip_grouping_internal_fields.
func (p *projector) stripMatchScores(row map[string]any) {
	delete(row, "speaker_match_scores")
	delete(row, "owner_recognition_diagnostics")
	delete(row, "owner_identity_observation_sha256")
	if resolution, ok := asMap(row["speaker_resolution"]); ok {
		delete(resolution, "input_membership_sha256")
		delete(resolution, "owner_profile_compared")
	}
	for _, s := range p.iterate(row[keyTranscripts], keyTranscripts) {
		segment, ok := asMap(s)
		if !ok {
			continue
		}
		for _, key := range []string{
			"speaker_match_scores", "speaker_word_seconds", "provider_speaker", "speaker_grouping_shadow",
			"speaker_grouping_shadow_expires_at", "speaker_grouping_internal",
		} {
			delete(segment, key)
		}
	}
}

// omitNoteClaims is render._omit_list_note_claims.
func omitNoteClaims(row map[string]any) {
	if structured, ok := asMap(row[keyStructured]); ok {
		delete(structured, "note_claims")
	}
}

// userCurated is fragment_visibility.is_user_curated.
func userCurated(row map[string]any) bool {
	for _, key := range []string{
		"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set",
	} {
		if truthy(row[key]) {
			return true
		}
	}
	return false
}

// completedBelowFloor is fragment_visibility.is_completed_below_floor.
func completedBelowFloor(row map[string]any) bool {
	if row[keyStatus] != statusCompleted || userCurated(row) {
		return false
	}
	decision, _ := asMap(row["relevance_decision"])
	return row["summary_blocked_reason"] == "content_below_floor" || decision["reason"] == "content_below_floor"
}

func ruleDiscard(decision any) bool {
	d, ok := asMap(decision)
	if !ok || d["verdict"] != "discard" || d["decided_by"] != "rule" {
		return false
	}
	switch d["reason"] {
	case "no_content_words", "filler_only", "mic_check", "empty_transcript":
		return true
	}
	return false
}

func relevanceDiscarded(row map[string]any) bool {
	decision, ok := asMap(row["relevance_decision"])
	return truthy(row["discarded"]) || (ok && decision["verdict"] == "discard" && !userCurated(row))
}

// heldForNotes is fragment_visibility.held_for_notes.
func (p *projector) heldForNotes(row map[string]any) bool {
	hold, _ := asMap(row["sync_processing_hold"])
	bridge, bridged := asMap(row["sync_bridge_pending"])
	waiting := (isTrue(hold["held"]) || bridged && truthy(bridge["target_id"])) && row["sync_relevance"] == "keep"
	goWaiting := truthy(row["sync_batch_session_id"]) && row["sync_batch_session_id"] == row["id"] &&
		row["sync_relevance"] == nil && row["summary_due_at"] != nil
	if !waiting && !goWaiting || row[keyStatus] != statusCompleted || !truthy(row["has_content"]) {
		return false
	}
	for _, key := range []string{
		"deleted", "sync_merged_into", "recording", "v3_derived", "summary_blocked_reason",
		"summary_output_present", "summary_completed_at",
	} {
		if truthy(row[key]) {
			return false
		}
	}
	if relevanceDiscarded(row) || ruleDiscard(row["relevance_decision"]) || completedBelowFloor(row) {
		return false
	}
	anchor, ok := epoch(hold["last_content_at"])
	if !ok || anchor == 0 {
		anchor, ok = epoch(row["finished_at"])
	}
	return ok && timestamp(p.now)-anchor < settlingMaxHoldSeconds
}

// epoch is fragment_visibility._epoch.
func epoch(v any) (float64, bool) {
	if t, ok := asTime(v); ok {
		return timestamp(t), true
	}
	return number(v)
}

// summaryOwed is home_titles.summary_owed.
func summaryOwed(row map[string]any) bool {
	return row["summary_due_at"] != nil && !summaryLanded(row)
}

func summaryLanded(row map[string]any) bool {
	return truthy(row["summary_completed_at"]) || truthy(row["summary_output_present"])
}

// repairWindowClosed is summary_delivery.repair_window_closed.
func (p *projector) repairWindowClosed(row map[string]any) bool {
	if p.firstWeekOpen(row) {
		return false
	}
	return p.pastAgeGate(row["summary_first_pending_at"]) || p.pastAgeGate(row["created_at"])
}

func (p *projector) firstWeekOpen(row map[string]any) bool {
	if !p.cfg.firstWeek {
		return false
	}
	stamp, ok := asMap(row["first_week_summary"])
	if !ok {
		return false
	}
	end, ok := epoch(stamp["window_end_at"])
	if !ok || !finite(end) || end <= 0 {
		return false
	}
	return timestamp(p.now) < end
}

// pastAgeGate is summary_delivery._past_age_gate.
func (p *projector) pastAgeGate(v any) bool {
	if p.cfg.ageGateSeconds == 0 {
		return false
	}
	cutoff := timestamp(p.now) - p.cfg.ageGateSeconds
	var value float64
	switch x := v.(type) {
	case time.Time:
		value = timestamp(micro(x))
	case string:
		t, ok := parseISO(x)
		if !ok {
			return false
		}
		value = timestamp(t)
	default:
		n, ok := number(v)
		if !ok {
			return false
		}
		value = n
	}
	return finite(value) && value > 0 && value < cutoff
}

// present is summary_delivery.present.
func present(structured any) bool {
	m, ok := asMap(structured)
	if !ok {
		return false
	}
	if overview, ok := m["overview"].(string); ok && pyStrip(overview) != "" {
		return true
	}
	sections := asList(m["sections"])
	for _, s := range sections {
		section, _ := asMap(s)
		if body, ok := section["body_markdown"].(string); ok && pyStrip(body) != "" {
			return true
		}
	}
	return false
}

// notesPending is home_titles.notes_pending.
func notesPending(structured any) bool {
	m, ok := asMap(structured)
	if !ok {
		return true
	}
	if validTitle(m[keyTitle]) != "" {
		return false
	}
	for _, key := range []string{"overview", "gist"} {
		if pyStrip(safeBody(m[key])) != "" {
			return false
		}
	}
	sections := asList(m["sections"])
	for _, s := range sections {
		if section, ok := asMap(s); ok && pyStrip(safeBody(section["body_markdown"])) != "" {
			return false
		}
	}
	return !truthy(m["action_items"]) && !truthy(m["events"])
}

// untitledPending is home_titles.untitled_pending.
func untitledPending(structured any) bool {
	m, _ := asMap(structured)
	return !strNonBlank(m[keyTitle]) || notesPending(structured)
}
