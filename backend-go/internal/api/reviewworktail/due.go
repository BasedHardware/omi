package reviewworktail

import (
	"regexp"
	"time"
)

func annotation(d Document) bool {
	if d["compatibility"] != nil {
		m := obj(d["compatibility"])
		if m == nil || !only(m, "metadata category relevance_score") || m["relevance_score"] != nil && !integer(m["relevance_score"], 1000) {
			return false
		}
		for _, k := range []string{"metadata", "category"} {
			if m[k] != nil {
				if _, ok := m[k].(string); !ok {
					return false
				}
			}
		}
	}
	if d["reminder_origin"] == nil {
		return true
	}
	o := obj(d["reminder_origin"])
	return only(o, "policy_revision input_revision speaker_evidence_revision source_at extracted_at review_reason") && (o["policy_revision"] == nil || o["policy_revision"] == "explicit-reminders-v1") && length(o["input_revision"], 1, 128) && length(o["speaker_evidence_revision"], 1, 128) && instant(o["source_at"]) && o["extracted_at"] != nil && instant(o["extracted_at"]) && (o["review_reason"] == nil || o["review_reason"] == "owner_unresolved")
}

func validEvidence(d Document) bool {
	if d["scope"] == "canonical" && (d["device_id"] != nil || d["kind"] == "local_screen") {
		return false
	}
	if d["version"] != nil && !length(d["version"], 0, 128) || d["excerpt_hash"] != nil && !regexp.MustCompile("^[a-f0-9]{64}$").MatchString(str(d["excerpt_hash"])) {
		return false
	}
	if raw := d["transcript_segment_ids"]; raw != nil {
		segments, ok := raw.([]any)
		if !ok {
			return false
		}
		for _, id := range segments {
			if !stable(id) {
				return false
			}
		}
	}
	start, sok := d["start_seconds"].(float64)
	end, eok := d["end_seconds"].(float64)
	return (d["start_seconds"] == nil || sok && start >= 0) && (d["end_seconds"] == nil || eok && end >= start)
}

func taskValues(d Document) bool {
	if d["due_confidence"] != nil && !number(d["due_confidence"], 1) || d["recurrence_rule"] != nil && !length(d["recurrence_rule"], 0, 128) {
		return false
	}
	for _, key := range []string{"recurrence_parent_id", "superseded_by"} {
		if d[key] != nil && !stable(d[key]) {
			return false
		}
	}
	if d["owner"] != nil && !one(d["owner"], "user other unknown") || d["priority"] != nil && !one(d["priority"], "high medium low") {
		return false
	}
	if d["description"] != nil && !length(d["description"], 1, 4096) || d["status"] != nil && !one(d["status"], "active completed cancelled superseded") {
		return false
	}
	return instant(d["due_at"]) && (d["due"] == nil || precision(d, obj(d["due"])))
}

func precision(task, d Document) bool {
	if !only(d, "kind date timezone instant expression year_basis reason") || d["expression"] != nil && !length(d["expression"], 0, 512) || d["reason"] != nil && !length(d["reason"], 0, 128) {
		return false
	}
	if d["year_basis"] != nil && !one(d["year_basis"], "spoken source_relative next_future_occurrence") {
		return false
	}
	zone := str(d["timezone"])
	if zone != "" {
		if _, err := time.LoadLocation(zone); err != nil || zone == "Local" {
			return false
		}
	}
	if d["kind"] == "instant" {
		return validInstant(task, d, zone)
	}
	if task["due_at"] != nil || d["instant"] != nil {
		return false
	}
	if d["kind"] == "date" {
		_, err := time.Parse(time.DateOnly, str(d["date"]))
		return err == nil && zone != ""
	}
	return d["date"] == nil && (d["kind"] == "none" || d["kind"] == "unresolved" && str(d["reason"]) != "")
}

func validInstant(task, d Document, zone string) bool {
	instant, err := time.Parse(time.RFC3339Nano, str(d["instant"]))
	if err != nil || d["date"] != nil || zone == "" {
		return false
	}
	if task["due_at"] != nil {
		at, err := time.Parse(time.RFC3339Nano, str(task["due_at"]))
		if err != nil || !instant.Equal(at) {
			return false
		}
	}
	task["due_at"] = d["instant"]
	return true
}
