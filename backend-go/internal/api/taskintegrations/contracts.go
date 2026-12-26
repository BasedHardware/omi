package taskintegrations

import (
	"maps"
	"math"
	"slices"
	"time"
)

// Contract selects a request or persisted response model.
type Contract string

// Slice 1 model contracts.
const (
	Intervention       Contract = "intervention"
	InterventionRecord Contract = "intervention_record"
	Feedback           Contract = "feedback"
	FeedbackRecord     Contract = "feedback_record"
	Outcome            Contract = "outcome"
	OutcomeRecord      Contract = "outcome_record"
	ContextSnapshot    Contract = "context"
	OpenLoopSnapshot   Contract = "open-loop"
	SnapshotReceipt    Contract = "snapshot_receipt"
	Projection         Contract = "projection"
	Decision           Contract = "decision"
)

// Validate applies the model's defaults, normalizes Firestore types and rejects extra fields.
func Validate(contract Contract, input any) (Document, []Issue) {
	normalized, issues := model(contract)(input)
	if doc, ok := normalized.(map[string]any); ok {
		return doc, issues
	}
	return nil, issues
}

// PublicFields removes internal receipt metadata before validating a persisted model.
func PublicFields(input Document) Document {
	out := maps.Clone(input)
	for _, key := range []string{"account_generation", "_request_hash", "_override_expires_at", "_receipt_id"} {
		delete(out, key)
	}
	return out
}

func model(contract Contract) check {
	switch contract {
	case Intervention, InterventionRecord:
		return interventionModel(contract == InterventionRecord)
	case Feedback, FeedbackRecord:
		return feedbackModel(contract == FeedbackRecord)
	case Outcome, OutcomeRecord:
		return outcomeModel(contract == OutcomeRecord)
	case ContextSnapshot:
		return contextModel()
	case OpenLoopSnapshot:
		return openLoopModel()
	case SnapshotReceipt:
		return object(required("snapshot_id", stableID), required("replaced", boolean), required("expires_at", awareTime))
	case Projection:
		return projectionModel()
	case Decision:
		return decisionModel()
	}
	return func(input any) (any, []Issue) { return fail(input, "value_error", "Unknown task receipt model") }
}

func subjectKind() check {
	return enum("candidate", "task", "workstream", "artifact", "decision")
}

func recommendationKind() check {
	return enum("candidate", "task", "workstream", "artifact", "decision", "agent_open_loop")
}

func signals() check {
	return enum("app", "person", "document", "meeting", "free_time", "dependency", "agent")
}

func interventionModel(record bool) check {
	fields := []field{
		required("surface", enum("suggested", "what_matters_now")),
		required("subject_kind", subjectKind()), required("subject_id", stableID),
		required("dedupe_key", stableID),
		defaulted("evidence_refs", array(evidenceModel(), 0, 50), []any{}),
		required("expires_at", awareTime),
	}
	if record {
		fields = append(fields, required("intervention_id", stableID), required("attribution_chain_id", stableID), required("created_at", awareTime))
	}
	return object(fields...)
}

func feedbackModel(record bool) check {
	fields := []field{
		required("subject_kind", subjectKind()), required("subject_id", stableID),
		optional("intervention_id", stableID),
		required("action", enum("do_now", "later", "dismiss", "accept_candidate", "edit", "complete")),
		optional("reason", enum("already_handled", "not_mine", "not_useful")),
		optional("context_snapshot_hash", sha256Text), optional("later_until", awareTime),
	}
	if record {
		fields = append(fields, required("feedback_id", stableID), required("attribution_chain_id", stableID),
			required("created_at", awareTime), optional("dedupe_key", stableID),
			defaulted("proposed_completion", boolean, false), optional("proposed_completion_candidate_id", stableID))
	}
	return refine(object(fields...), func(doc Document) string {
		action := String(doc, "action")
		switch {
		case doc["reason"] != nil && action != "dismiss":
			return "reason is only valid for dismiss feedback"
		case doc["later_until"] != nil && action != "later":
			return "later_until is only valid for later feedback"
		case doc["intervention_id"] == nil && (action == "do_now" || action == "later" || action == "dismiss"):
			return action + " feedback requires intervention_id"
		default:
			return ""
		}
	})
}

func outcomeModel(record bool) check {
	fields := []field{required("attribution_chain_id", stableID), required("subject_kind", subjectKind()),
		required("subject_id", stableID), required("outcome_code", enum(
			"task_completed", "artifact_approved", "artifact_delivered", "decision_resolved", "agent_output_applied", "workstream_advanced")),
	}
	if record {
		fields = append(fields, required("outcome_id", stableID), required("occurred_at", awareTime))
	}
	return object(fields...)
}

func contextModel() check {
	match := refine(object(required("subject_kind", recommendationKind()), required("subject_id", stableID),
		required("signals", array(signals(), 1, 4))), uniqueSignals("signals"))
	return object(defaulted("schema_version", version, int64(1)), required("device_id", stableID),
		required("snapshot_id", stableID), defaulted("matches", array(match, 0, 32), []any{}),
		required("generated_at", awareTime), required("expires_at", awareTime))
}

func openLoopModel() check {
	loop := object(required("loop_id", stableID),
		required("kind", enum("task", "artifact", "decision", "approval", "external_wait")),
		required("subject_id", stableID), required("status", enum("open", "blocked", "awaiting_user", "awaiting_external")),
		required("next_action_code", stableID), optional("blocking_on_id", stableID), required("updated_at", awareTime))
	return object(defaulted("schema_version", version, int64(1)), required("device_id", stableID),
		required("owner", stableID), required("runtime_id", stableID), required("workstream_id", stableID),
		required("conversation_id", stableID), required("context_packet_version", stableID), optional("checkpoint_ref", stableID),
		defaulted("open_loop_snapshot", array(loop, 0, 32), []any{}), required("generated_at", awareTime), required("expires_at", awareTime))
}

func evidenceModel() check {
	return refine(object(
		required("kind", enum("conversation", "memory_item", "workstream_event", "artifact", "chat_message", "local_screen", "external")),
		required("id", stableID), optional("version", text(0, 128)), required("scope", enum("canonical", "device_local")),
		optional("device_id", stableID), optional("excerpt_hash", sha256Text),
		optional("transcript_segment_ids", array(stableID, 0, -1)),
		optional("start_seconds", number(0, math.MaxFloat64)), optional("end_seconds", number(0, math.MaxFloat64)),
	), func(doc Document) string {
		scope := String(doc, "scope")
		start, hasStart := doc["start_seconds"].(float64)
		end, hasEnd := doc["end_seconds"].(float64)
		switch {
		case scope == "device_local" && doc["device_id"] == nil:
			return "device_local evidence requires device_id"
		case scope == "canonical" && doc["device_id"] != nil:
			return "canonical evidence cannot carry device_id"
		case String(doc, "kind") == "local_screen" && scope != "device_local":
			return "local_screen evidence must be device_local"
		case hasStart && hasEnd && end < start:
			return "end_seconds must be greater than or equal to start_seconds"
		default:
			return ""
		}
	})
}

func projectionModel() check {
	recommendation := object(required("intervention_id", stableID), required("output_version", stableID),
		required("subject_kind", recommendationKind()), required("subject_id", stableID),
		required("feedback_subject_kind", subjectKind()), required("feedback_subject_id", stableID),
		optional("destination_task_id", stableID), optional("destination_workstream_id", stableID),
		required("headline", text(1, 256)), required("why_now", text(1, 1024)), optional("goal_or_workstream_label", text(0, 256)),
		required("recommended_action", text(1, 128)), optional("alternative_action", text(0, 128)),
		required("evidence_preview", text(0, 512)), required("evidence_refs", array(evidenceModel(), 1, 50)),
		required("dedupe_key", stableID), required("expires_at", awareTime))
	return object(defaulted("schema_version", version, int64(1)), required("evaluation_id", stableID),
		required("output_version", stableID), required("material_version", stableID), required("generated_at", awareTime),
		required("expires_at", awareTime), required("recommendations", array(recommendation, 0, 3)))
}

func decisionModel() check {
	facts := refine(object(optional("days_to_due", number(-math.MaxFloat64, math.MaxFloat64)), defaulted("someone_blocked", boolean, false),
		required("has_concrete_next_action", boolean), defaulted("focused_goal_linked", boolean, false),
		defaulted("context_match_signals", array(signals(), 0, 4), []any{}), required("capture_confidence", number(0, 1))),
		uniqueSignals("context_match_signals"))
	eligibility := object(required("open", boolean), required("unexpired", boolean), required("passes_recommendation_gates", boolean),
		required("recent_material_activity", boolean), required("inside_due_window", boolean))
	return object(required("evaluation_id", stableID), required("subject_kind", recommendationKind()), required("subject_id", stableID),
		required("shortlist_ids", array(stableID, 0, 20)), required("facts_snapshot", facts), required("eligibility", eligibility),
		required("prompt_version", stableID), required("policy_version", stableID), required("fact_definition_version", stableID),
		required("model_version", stableID), required("decision_summary", text(0, 1024)), required("reason_codes", array(text(0, -1), 0, 8)),
		defaulted("evidence_refs", array(evidenceModel(), 0, 50), []any{}), required("final_output_ref", stableID),
		required("evaluated_at", awareTime), required("expires_at", awareTime))
}

func uniqueSignals(key string) func(Document) string {
	return func(doc Document) string {
		list, ok := doc[key].([]any)
		if !ok {
			return ""
		}
		for i, signal := range list {
			if slices.Contains(list[:i], signal) {
				return key + " must be unique"
			}
		}
		return ""
	}
}

func refine(validate check, rule func(Document) string) check {
	return func(input any) (any, []Issue) {
		result, issues := validate(input)
		if doc, ok := result.(map[string]any); ok && len(issues) == 0 {
			if message := rule(doc); message != "" {
				return nil, []Issue{{Type: "value_error", Input: input, Message: "Value error, " + message, Context: Document{"error": Document{}}}}
			}
		}
		return result, issues
	}
}

// String returns a string field, or an empty string for an absent or ill-typed field.
func String(doc Document, key string) string {
	if value, ok := doc[key].(string); ok {
		return value
	}
	return ""
}

// Time returns a normalized timestamp field.
func Time(doc Document, key string) time.Time {
	if value, ok := doc[key].(time.Time); ok {
		return value
	}
	return time.Time{}
}
