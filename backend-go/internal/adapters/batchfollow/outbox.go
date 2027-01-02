package batchfollow

import (
	"maps"
)

// updateOutbox ports the ordinary sync producer transaction
// (backend/utils/enrichment/outbox.py:522-699). Preserve active leases and
// routing; a new part dirties the obligation once, a retried part never does.
func (p EnrichmentPolicy) updateOutbox(old document, uid, language, cid, rowID, token string, now float64) (document, bool, error) {
	if outboxParked(old) {
		return old, false, nil
	}
	row := maps.Clone(old)
	if row == nil {
		row = make(document)
	}
	dormant := old["dormant"] == true
	row["language"], row["version"] = language, int64(number(old["version"]))+1
	row["latest_pending_at"] = max(now, number(old["latest_pending_at"]))
	if dormant && old["finalization_owner_parked"] == true {
		return row, false, nil
	}
	row["document_id"], row["uid"], row["conversation_id"] = rowID, uid, cid
	row["dormant"], row["effects_only"], row["summary_repair"] = false, false, false
	delete(row, "batch_rollout_engine")
	delete(row, "batch_rollout_accepted_at")
	// Reopened work must not inherit the previous obligation's Firestore TTL.
	if _, ok := row["expires_at"]; ok {
		row["expires_at"] = nil
	}
	if row["summary_lane"] == nil {
		row["summary_lane"] = "batch"
	}
	p.stampSummary(row, old, dormant, now)
	due := p.dueAt(row, false, dormant, now)
	row["due_at"] = due
	if old["sync_hold"] == true && old["merge_hold"] != true && !dormant {
		row["sync_hold_requested"] = true
	}
	if dormant {
		resetDormant(row)
	}
	dispatch, err := p.binding(old, false, dormant)
	if err != nil {
		return nil, false, err
	}
	if dispatch.valid() {
		row["dispatch"] = dispatch.fields()
	} else {
		row["dispatch"] = nil
	}
	if old == nil {
		row["lease_until"] = 0
	}
	wake := old == nil || dormant || number(old["task_due_at"]) > due
	if wake {
		row["task_token"], row["task_due_at"] = token, due
	}
	return row, wake && dispatch.valid(), nil
}

func number(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	default:
		return 0
	}
}

func outboxParked(row document) bool {
	switch row["summary_blocked_reason"] {
	case "empty_output_exhausted", "empty_output_lifetime_exhausted":
		return true
	}
	return row["age_gate_parked"] == true || row["deferred_reason"] == "age_gate_72h"
}

func (p EnrichmentPolicy) stampSummary(row, old document, dormant bool, now float64) {
	if dormant || old["first_pending_at"] == nil {
		row["first_pending_at"] = now
	}
	if dormant || old["first_summary_policy"] == nil {
		if p.FirstSummary != nil {
			row["first_summary_policy"] = p.FirstSummary
			source := "creation"
			if old != nil && !dormant {
				source = "fallback"
			}
			row["first_summary_policy_source"] = source
		}
	}
}

func (p EnrichmentPolicy) dueAt(row document, endTail, dormant bool, now float64) float64 {
	settle := p.Settle.Seconds()
	if settle <= 0 {
		settle = 600
	}
	due := now + settle
	if endTail {
		due = now + 10
	}
	if !endTail || dormant {
		due = max(due, number(row["due_at"]))
	}
	first := number(row["first_pending_at"])
	deadline := p.FirstSummaryDeadline.Seconds()
	if deadline <= 0 {
		deadline = 120
	}
	policy := field[document](row, "first_summary_policy")
	if stored := number(policy["first_summary_deadline_seconds"]); stored > 0 {
		deadline = stored
	}
	if row["summary_seen"] != true && (policy == nil || policy["first_summary_enabled"] == true) {
		limit := first + deadline
		if previous := number(row["summary_deadline_at"]); previous > 0 {
			limit = min(limit, previous)
		}
		row["summary_deadline_at"] = limit
		due = min(due, limit)
	}
	if p.DemandProcessing {
		due = min(due, first+3540)
	}
	return due
}

func (p EnrichmentPolicy) binding(old document, backfill, dormant bool) (Dispatch, error) {
	if old == nil && backfill && p.BackfillRouting {
		if !p.Backfill.valid() {
			return Dispatch{}, ErrConfiguration
		}
		return p.Backfill, nil
	}
	if old == nil || dormant {
		return p.Default, nil
	}
	return dispatchOf(old), nil
}

func resetDormant(row document) {
	delete(row, "merge_hold")
	delete(row, "sync_hold_requested")
	switch row["held_reason"] {
	case "transcript_unreadable":
		row["held_reason"], row["held_at"] = nil, nil
	case "v3_custody_conflict":
		for _, field := range []string{"held_reason", "held_at", "v3_custody_defers", "deferred_reason", "deferred_since"} {
			delete(row, field)
		}
	}
}
