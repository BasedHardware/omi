package supportadmin

import (
	"context"
	"encoding/json"
	"maps"
	"regexp"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (s service) reportDates(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	dates, err := s.ports.Feedback.ReportDates(ctx, call, req.limit)
	if err != nil {
		return apix.Output{}, unavailable("Feedback reports unavailable")
	}
	if dates == nil {
		dates = []string{}
	}
	return output(map[string]any{"dates": dates})
}

func (s service) report(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	date := req.attributes.ReportDate
	row, err := s.ports.Feedback.Report(ctx, call, date)
	if err != nil {
		return apix.Output{}, readError(err, "No feedback report for "+date)
	}
	out := fields(row, "date", "generated_at", "total_negative", "truncated")
	for _, key := range []string{"counts_by_surface", "counts_by_reason", "counts_by_platform"} {
		counts := make(map[string]int64)
		values := objectField(row[key])
		for label, value := range values {
			if count, ok := value.(int64); ok {
				counts[label] = count
			}
		}
		out[key] = counts
	}
	entries := make([]map[string]any, 0)
	for _, entry := range list(row["entries"]) {
		event := objectField(entry["event"])
		pointer := objectField(entry["context"])
		entries = append(entries, map[string]any{"event": feedbackEvent(event), "context": feedbackPointer(pointer)})
	}
	out["entries"] = entries
	if _, ok := out["truncated"]; !ok {
		out["truncated"] = false
	}
	return output(out)
}

func feedbackEvent(event map[string]any) map[string]any {
	return withNulls(event, "id", "uid", "surface", "target_kind", "target_id", "value", "created_at", "reason",
		"comment", "platform", "app_version", "app_id", "chat_session_id", "target_created_at", "langsmith_run_id",
		"prompt_name", "prompt_commit", "feedback_id", "feedback_kind", "app_build", "client_app_namespace",
		"client_app_profile", "backend_release", "model_name", "model_version", "trace_id", "correlation_id",
		"related_conversation_id")
}

func feedbackPointer(row map[string]any) map[string]any {
	out := map[string]any{"follow_up_count": 0, "follow_up_window_seconds": 0, "truncated_before": false, "truncated_after": false}
	maps.Copy(out, fields(row, "follow_up_count", "follow_up_window_seconds", "truncated_before", "truncated_after"))
	maps.Copy(out, withNulls(row, "event_id", "uid", "target_kind", "target_id", "resolution_error"))
	turns := make([]map[string]any, 0)
	for _, turn := range list(row["turns"]) {
		turns = append(turns, withNulls(turn, "message_id", "sender", "created_at", "chat_session_id", "position", "seconds_from_rated"))
	}
	out["turns"] = turns
	return out
}

func (s service) feedbackContext(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	result, err := s.ports.Chat.FeedbackContext(ctx, call, req.target, ContextQuery{
		EventID: req.attributes.EventID, ReportDate: req.attributes.ReportDate,
	})
	if err != nil {
		return apix.Output{}, readError(err, absentRecordMessage(req.attributes))
	}
	if result.Turns == nil {
		result.Turns = []ContextTurn{}
	}
	if result.Unavailable == nil {
		result.Unavailable = []string{}
	}
	return output(result)
}

// FairStateProjection is the Firestore field mask and the response allowlist.
func FairStateProjection() []string {
	return []string{"stage", "violation_count_7d", "violation_count_30d", "last_violation_at", "throttle_until",
		"restrict_until", "last_classifier_score", "last_classifier_type", "reset_by", "reset_at", "cleared_by", "cleared_at",
		"stage_entered_at", "warning_until", "last_case_ref", "updated_at"}
}

func fairStateFields(row map[string]any) map[string]any {
	return fairFields(row, FairStateProjection()...)
}

// Preserve integral doubles and Python's six fractional digits on timestamps.
func fairFields(row map[string]any, names ...string) map[string]any {
	out := fields(row, names...)
	for k, v := range out {
		switch x := v.(type) {
		case float64:
			out[k] = apix.Float(x)
		case time.Time:
			if x.Nanosecond() != 0 {
				out[k] = x.UTC().Format("2006-01-02T15:04:05.000000Z")
			}
		}
	}
	return out
}

var evidenceID = regexp.MustCompile(`^[\p{L}\p{N}_.:-]{1,128}$`)

// FairEventProjection is the Firestore field mask for the content route.
func FairEventProjection() []string {
	return []string{"session_id", "trigger", "window_speech_ms", "thresholds_ms", "classifier", "enforcement_action",
		"previous_stage", "new_stage", "created_at", "case_ref", "resolved", "resolved_at", "resolved_by", "admin_notes"}
}

func fairEventFields(row map[string]any) map[string]any {
	out := fairFields(row, FairEventProjection()...)
	for data, keys := range map[string][]string{
		"window_speech_ms": {"daily_ms", "three_day_ms", "weekly_ms"}, "thresholds_ms": {"daily", "three_day", "weekly"},
	} {
		if value, ok := row[data].(map[string]any); ok {
			out[data] = fairFields(value, keys...)
		}
	}
	if row["classifier"] != nil {
		classifier := objectField(row["classifier"])
		clean := fairFields(classifier, "misuse_score", "usage_type", "confidence", "model", "prompt_version")
		evidence := make([]map[string]any, 0)
		for _, proof := range list(classifier["evidence"]) {
			if id, ok := proof["conversation_id"].(string); ok && evidenceID.MatchString(id) {
				evidence = append(evidence, map[string]any{"conversation_id": id})
			}
		}
		clean["evidence"] = evidence
		out["classifier"] = clean
	}
	return out
}

func fields(row map[string]any, keys ...string) map[string]any {
	clean := make(map[string]any, len(keys))
	for _, key := range keys {
		if value, ok := row[key]; ok {
			switch value.(type) {
			case nil, bool, string, int, int64, float64, json.Number, time.Time:
				clean[key] = value
			}
		}
	}
	return clean
}

func withNulls(row map[string]any, keys ...string) map[string]any {
	clean := fields(row, keys...)
	for _, key := range keys {
		if _, found := clean[key]; !found {
			clean[key] = nil
		}
	}
	return clean
}

func list(raw any) []map[string]any {
	switch values := raw.(type) {
	case []map[string]any:
		return values
	case []any:
		rows := make([]map[string]any, 0, len(values))
		for _, item := range values {
			if row, ok := item.(map[string]any); ok {
				rows = append(rows, row)
			}
		}
		return rows
	default:
		return nil
	}
}

func objectField(raw any) map[string]any {
	if row, ok := raw.(map[string]any); ok {
		return row
	}
	return nil
}

func textField(row map[string]any, key string) string {
	if value, ok := row[key].(string); ok {
		return value
	}
	return ""
}
