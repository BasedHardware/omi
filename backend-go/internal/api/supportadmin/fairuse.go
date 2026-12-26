package supportadmin

import (
	"context"
	"encoding/json"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func stage(state FairState) string {
	if value, ok := state.Fields["stage"].(string); ok {
		return value
	}
	return "none"
}

func (s service) flagged(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	rows, err := s.ports.FairUse.Flagged(ctx, call, req.attributes.Stage, req.limit)
	if err != nil {
		return apix.Output{}, unavailable("Fair-use state unavailable")
	}
	users := make([]map[string]any, 0, len(rows))
	for _, row := range rows {
		projected := fairStateFields(row)
		projected["uid"], projected["id"] = row["uid"], row["id"]
		users = append(users, projected)
	}
	return output(map[string]any{"users": users, "fair_use_enabled": s.cfg.FairUseEnabled})
}

func (s service) userDetail(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	state, err := s.ports.FairUse.State(ctx, call, req.target)
	if err != nil {
		return apix.Output{}, unavailable("Fair-use state unavailable")
	}
	events, err := s.ports.FairUse.Events(ctx, call, req.target)
	if err != nil {
		return apix.Output{}, unavailable("Fair-use events unavailable")
	}
	projected := make([]map[string]any, 0, len(events))
	for _, row := range events {
		event := fairEventFields(row)
		event["id"] = row["id"]
		projected = append(projected, event)
	}
	return output(map[string]any{"uid": req.target.String(), "state": fairStateFields(state.Fields),
		"events": projected, "current_speech_ms": s.ports.Meter.Speech(ctx, call, req.target)})
}

func (s service) caseDetail(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	event, err := s.ports.FairUse.CaseEvent(ctx, call, req.target, req.locator.EventID, req.attributes.CaseRef, true)
	if err != nil {
		return apix.Output{}, readError(err, absentRecordMessage(req.attributes))
	}
	body := fairEventFields(event)
	body["uid"], body["event_id"] = req.target.String(), req.locator.EventID
	return output(body)
}

func invalidFairResponse() (apix.Output, error) {
	return apix.Output{Status: 500, Reason: reasonUnavailable, Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}, Raw: []byte("Internal Server Error")}, nil
}

func invalidField(row map[string]any, key string) bool {
	_, exists := row[key]
	_, valid := row[key].(string)
	return exists && !valid
}

func eventTime(raw any) (*time.Time, bool) {
	if raw == nil || raw == "" || raw == false || raw == int64(0) {
		return nil, true
	}
	stamp := storedTime(raw)
	return stamp, stamp != nil
}

func (s service) publicCase(ctx context.Context, call apix.Call, req request) (apix.Output, error) {
	if err := s.resolve(ctx, call, &req); err != nil {
		return apix.Output{}, err
	}
	state, err := s.readTarget(ctx, call, req.target, false)
	if err != nil {
		return apix.Output{}, err
	}
	req.state = state
	event, err := s.ports.FairUse.CaseEvent(ctx, call, req.target, req.locator.EventID, req.attributes.CaseRef, false)
	if err != nil {
		return apix.Output{}, readError(err, "Case not found")
	}
	fair, reason, err := s.effectiveState(ctx, call, req.target, req.state)
	if err != nil {
		return apix.Output{}, err
	}
	created, validCreated := eventTime(event["created_at"])
	updated, validUpdated := eventTime(event["resolved_at"])
	if invalidField(fair.Fields, "stage") || !validCreated || !validUpdated {
		return invalidFairResponse()
	}
	if updated == nil {
		updated = created
	}
	return apix.Output{Reason: reason, Body: map[string]any{"case_ref": req.attributes.CaseRef, "stage": stage(fair),
		"message": fairMessage(stage(fair), req.attributes.CaseRef), "created_at": created, "updated_at": updated,
		"support_email": "team@basedhardware.com"}}, nil
}

func (s service) userStatus(ctx context.Context, call apix.Call, _ request) (apix.Output, error) {
	uid, ok := ParseTarget(call.Tenant())
	if !ok {
		return apix.Output{}, invalid("Invalid target uid")
	}
	target, err := s.readTarget(ctx, call, uid, true)
	if err != nil {
		return apix.Output{}, err
	}
	fair, reason, err := s.effectiveState(ctx, call, uid, target)
	if err != nil {
		return apix.Output{}, err
	}
	ref := textField(fair.Fields, "last_case_ref")
	speech := s.ports.Meter.Speech(ctx, call, uid)
	if invalidField(fair.Fields, "stage") || invalidField(fair.Fields, "last_case_ref") {
		return invalidFairResponse()
	}
	return apix.Output{Reason: reason, Body: s.statusBody(ctx, call, uid, fair, ref, speech)}, nil
}

func (s service) statusBody(ctx context.Context, call apix.Call, uid TargetUID, fair FairState, ref string, speech Speech) map[string]any {
	cfg := s.cfg
	dg := map[string]any{"daily_limit_ms": cfg.DGBudgetMS, "used_ms": 0, "remaining_ms": cfg.DGBudgetMS,
		"exhausted": false, "resets_at": nil}
	if cfg.FairUseEnabled && cfg.DGBudgetMS > 0 {
		if used, ok := s.ports.Meter.DGBudget(ctx, call, uid); ok {
			day := s.ports.Clock.Now().UTC().Truncate(24 * time.Hour).Add(24 * time.Hour)
			dg["used_ms"], dg["remaining_ms"], dg["exhausted"], dg["resets_at"] = used, max(0, cfg.DGBudgetMS-used), used >= cfg.DGBudgetMS, day
		}
	}
	return map[string]any{
		"stage": stage(fair), "case_ref": ref, "message": fairMessage(stage(fair), ref),
		"speech_hours_today": decimal(hours(speech.Daily)), "speech_hours_3day": decimal(hours(speech.ThreeDay)), "speech_hours_weekly": decimal(hours(speech.Weekly)),
		"limits": map[string]json.Number{"daily_hours": decimal(hours(cfg.DailyMS)), "three_day_hours": decimal(hours(cfg.ThreeDayMS)), "weekly_hours": decimal(hours(cfg.WeeklyMS))},
		"usage_pct": map[string]json.Number{"daily": decimal(percent(speech.Daily, cfg.DailyMS)),
			"three_day": decimal(percent(speech.ThreeDay, cfg.ThreeDayMS)), "weekly": decimal(percent(speech.Weekly, cfg.WeeklyMS))},
		"dg_budget": dg,
	}
}

func decimal(v float64) json.Number {
	text := strconv.FormatFloat(v, 'f', -1, 64)
	if !strings.Contains(text, ".") {
		text += ".0"
	}
	return json.Number(text)
}

// Python rounds the binary quotient directly to decimal places. Scaling
// before rounding changes half-way results such as 0.005 hours.
func rounded(value float64, places int) float64 {
	result, err := strconv.ParseFloat(strconv.FormatFloat(value, 'f', places, 64), 64)
	if err != nil {
		return value
	}
	return result
}

func hours(ms int64) float64 { return rounded(float64(ms)/3600000, 2) }

func percent(used, limit int64) float64 {
	if limit <= 0 {
		return 0
	}
	return rounded(float64(used)/float64(limit)*100, 1)
}

func (s service) effectiveState(ctx context.Context, call apix.Call, uid TargetUID, target TargetState) (FairState, apix.Reason, error) {
	state, err := s.ports.FairUse.State(ctx, call, uid)
	if err != nil {
		return FairState{}, "", unavailable("Fair-use state unavailable")
	}
	if target.DeletionBlocks || !target.OnDataPlane || state.Version.IsZero() {
		return state, "", nil
	}
	patch := expiryPatch(state, s.ports.Clock.Now().UTC(), s.cfg)
	if patch == nil {
		return state, "", nil
	}
	result, changed, err := s.ports.Expiry.Normalize(ctx, call, uid, state, patch)
	if err != nil {
		return FairState{}, "", unavailable("Fair-use state unavailable")
	}
	// A legacy warning deadline alone does not change the cached stage.
	// Python invalidates on a decay compare miss, even after a renewal.
	_, transition := patch["stage"]
	if stage(result) != stage(state) || (transition && (changed || stage(state) != "restrict")) {
		return result, s.invalidate(ctx, call, uid), nil
	}
	return result, "", nil
}

func (s service) invalidate(ctx context.Context, call apix.Call, uid TargetUID) apix.Reason {
	if err := s.ports.Meter.Invalidate(ctx, call, uid); err != nil {
		return reasonUnavailable
	}
	return ""
}

func expiryPatch(state FairState, now time.Time, cfg Config) map[string]any {
	current := stage(state)
	if current != "restrict" && (!cfg.DecayEnabled || (current != "warning" && current != "throttle")) {
		return nil
	}
	deadline := storedTime(state.Fields[current+"_until"])
	if deadline != nil && !now.After(*deadline) {
		return nil
	}
	if current == "warning" && deadline == nil {
		anchor := storedTime(state.Fields["last_violation_at"])
		if anchor == nil {
			anchor = &now
		}
		end := anchor.Add(cfg.QuietPeriod)
		if !now.After(end) {
			return map[string]any{"warning_until": end, "updated_at": now}
		}
	}
	patch := map[string]any{current + "_until": nil, "updated_at": now}
	switch current {
	case "restrict":
		patch["stage"] = "throttle"
		if cfg.DecayEnabled {
			patch["stage_entered_at"], patch["throttle_until"], patch["warning_until"] = now, now.Add(cfg.QuietPeriod), nil
		}
	case "throttle":
		patch["stage"], patch["stage_entered_at"], patch["warning_until"] = "warning", now, now.Add(cfg.QuietPeriod)
	case "warning":
		patch["stage"], patch["stage_entered_at"] = "none", now
	}
	return patch
}

func fairMessage(current, ref string) string {
	note := ""
	if ref != "" {
		note = " Your case reference is " + ref + "."
	}
	switch current {
	case "warning":
		return "Your usage is higher than typical. Omi is designed for personal conversations. If non-personal content transcription continues, your service may be adjusted." + note
	case "throttle":
		return "Your account is flagged for high non-personal usage. Your transcription is not limited right now. If this continues, cloud transcription may be limited. Contact support at team@basedhardware.com if you believe this is an error. Please quote your case reference when contacting support." + note
	case "restrict":
		return "Your cloud transcription is temporarily limited. On-device transcription continues normally. Contact support at team@basedhardware.com to discuss your usage and resolve this. Please quote your case reference when contacting support." + note
	default:
		return "Your usage is within normal limits."
	}
}
