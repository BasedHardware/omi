package integrations

import (
	"context"
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func healthNumber(name string, raw any, integer bool) (any, []apix.Issue) {
	kind, msg := "float", "Input should be a valid number"
	if integer {
		kind, msg = "int", "Input should be a valid integer"
	}
	bad := func(code, detail string) (any, []apix.Issue) {
		return nil, []apix.Issue{fieldError(name, kind+code, msg+detail, raw)}
	}
	var text string
	switch v := raw.(type) {
	case bool:
		text = "0"
		if v {
			text = "1"
		}
	case json.Number:
		text = v.String()
	case string:
		text = strings.TrimSpace(v)
	default:
		return bad("_type", "")
	}
	if integer {
		if n, e := strconv.ParseInt(text, 10, 64); e == nil {
			return n, nil
		}
	}
	n, err := strconv.ParseFloat(text, 64)
	if err != nil || math.IsNaN(n) || math.IsInf(n, 0) {
		return bad("_parsing", ", unable to parse string as "+map[bool]string{true: "an integer", false: "a number"}[integer])
	}
	if !integer {
		return n, nil
	}
	if _, ok := raw.(string); ok && (strings.ContainsAny(text, "eE") || math.Trunc(n) != n) {
		return bad("_parsing", ", unable to parse string as an integer")
	}
	if math.Trunc(n) != n {
		return bad("_from_float", ", got a number with a fractional part")
	}
	if n >= 1<<63 || n < -(1<<63) {
		return bad("_parsing", "")
	}
	return int64(n), nil
}

func records(name string, raw any) (any, []apix.Issue) {
	rows, ok := raw.([]any)
	if !ok {
		return nil, []apix.Issue{fieldError(name, "list_type", "Input should be a valid list", raw)}
	}
	var issues []apix.Issue
	for i, item := range rows {
		if _, valid := item.(map[string]any); !valid {
			issue := fieldError(name, "dict_type", "Input should be a valid dictionary", item)
			issue.Loc = append(issue.Loc, i)
			issues = append(issues, issue)
		}
	}
	return nativeNumbers(rows), issues
}

// Preserve the distinction between integer and double values inside device records.
func nativeNumbers(v any) any {
	switch value := v.(type) {
	case json.Number:
		if n, err := value.Int64(); err == nil {
			return n
		}
		if f, err := value.Float64(); err == nil {
			return f
		}
	case map[string]any:
		for k, item := range value {
			value[k] = nativeNumbers(item)
		}
	case []any:
		for i, item := range value {
			value[i] = nativeNumbers(item)
		}
	}
	return v
}

func healthFields(obj map[string]any) (map[string]any, error) {
	out := map[string]any{"period_days": int64(7)}
	var issues []apix.Issue
	for _, name := range []string{
		"period_days", "total_steps", "average_steps_per_day", "daily_steps", "total_sleep_hours", "total_in_bed_hours",
		"sleep_sessions_count", "sleep_sessions", "daily_sleep", "heart_rate_average", "heart_rate_min", "heart_rate_max",
		"total_active_energy", "average_active_energy_per_day", "daily_active_energy", "workouts"} {
		raw, present := obj[name]
		var problems []apix.Issue
		switch name {
		case "daily_steps", "sleep_sessions", "daily_sleep", "daily_active_energy", "workouts":
			if raw == nil {
				out[name] = []any{}
			} else {
				out[name], problems = records(name, raw)
			}
		default:
			if raw == nil && (!present || name != "period_days") {
				continue
			}
			out[name], problems = healthNumber(name, raw, name == "period_days" || name == "total_steps" || name == "sleep_sessions_count")
		}
		issues = append(issues, problems...)
	}
	if len(issues) > 0 {
		return nil, apix.Invalid(issues...)
	}
	return out, nil
}

func healthReport(d map[string]any) (map[string]any, []string) {
	days, ok := d["period_days"].(int64)
	if !ok {
		days = 7
	}
	divisor := float64(max(days, 1))
	report := map[string]any{"period_days": days, "steps": map[string]any{}, "sleep": map[string]any{}, "heart_rate": map[string]any{}, "active_energy": map[string]any{}, "workouts": d["workouts"]}
	types := []string{"period_days"}
	if steps, ok := d["total_steps"].(int64); ok {
		avg, provided := d["average_steps_per_day"].(float64)
		if !provided || avg == 0 {
			avg = float64(steps) / divisor
		}
		report["steps"] = map[string]any{"total": steps, "average_per_day": avg, "period_days": days, "daily": d["daily_steps"]}
		types = append(types, "steps")
	}
	sessions, haveSessions := d["sleep_sessions"].([]any)
	if d["total_sleep_hours"] != nil || haveSessions && len(sessions) > 0 {
		report["sleep"] = sleepReport(d, sessions)
		types = append(types, "sleep")
	}
	if d["heart_rate_average"] != nil {
		report["heart_rate"] = map[string]any{"average": d["heart_rate_average"], "minimum": d["heart_rate_min"], "maximum": d["heart_rate_max"]}
		types = append(types, "heart_rate")
	}
	if energy, ok := d["total_active_energy"].(float64); ok {
		avg, provided := d["average_active_energy_per_day"].(float64)
		if !provided || avg == 0 {
			avg = energy / divisor
		}
		report["active_energy"] = map[string]any{"total": energy, "average_per_day": avg, "daily": d["daily_active_energy"]}
		types = append(types, "active_energy")
	}
	if rows, ok := d["workouts"].([]any); ok && len(rows) > 0 {
		types = append(types, "workouts")
	}
	return report, types
}

func (w writes) syncHealth(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	obj, err := apix.ModelObject(in)
	if err != nil {
		return apix.Output{}, err
	}
	fields, err := healthFields(obj)
	if err != nil {
		return apix.Output{}, err
	}
	report, types := healthReport(fields)
	t := w.clock.Now().UTC().Truncate(time.Microsecond)
	format := "2006-01-02T15:04:05"
	if t.Nanosecond() != 0 {
		format += ".000000"
	}
	stamp := t.Format(format + "-07:00")
	patch := map[string]any{"connected": true, "health_data": report, "last_synced": stamp}
	if err = w.store.Save(ctx, call, "apple_health", patch, w.clock.Now()); err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Body: map[string]any{"status": "ok", "app_key": "apple_health", "synced_at": stamp, "data_types_synced": types}}, nil
}

func sleepReport(d map[string]any, sessions []any) map[string]any {
	sleep := map[string]any{"sessions": sessions, "daily": d["daily_sleep"]}
	for k, field := range map[string]string{"total_sleep_hours": "total_sleep_hours", "total_in_bed_hours": "total_in_bed_hours", "sessions_count": "sleep_sessions_count"} {
		sleep[k] = d[field]
		if sleep[k] == nil || sleep[k] == float64(0) {
			sleep[k] = int64(0)
		}
	}
	return sleep
}
