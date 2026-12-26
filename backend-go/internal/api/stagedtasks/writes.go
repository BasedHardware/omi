package stagedtasks

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Score retains request order when a historical and a public ID coincide.
type Score struct {
	ID    string
	Value int64
}

// Staging supplies the released desktop staging mutations.
type Staging interface {
	Stage(context.Context, apix.Call, Document) (Document, error)
	DeleteStage(context.Context, apix.Call, string) error
	Clear(context.Context, apix.Call) (Document, error)
	Scores(context.Context, apix.Call, []Score) error
}

// WritesUnit exposes staging separately from the read-only selection.
func WritesUnit(store Staging) apix.Unit {
	const base = "/v1/staged-tasks"
	routes := []apix.Route{
		route(apix.EffectMutation, "POST", base, 1<<20, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			row, err := stageBody(in.Body)
			if err != nil {
				return apix.Output{}, err
			}
			candidate, err := store.Stage(ctx, c, row)
			if err != nil {
				return apix.Output{}, err
			}
			result := candidateRow(candidate)
			result["completed"] = candidate["status"] != "pending"
			return apix.Output{Body: result}, nil
		}),
		route(apix.EffectMutation, "DELETE", base, apix.BodyNone, func(ctx context.Context, c apix.Call, _ apix.Input) (apix.Output, error) {
			body, err := store.Clear(ctx, c)
			return apix.Output{Body: body}, err
		}),
		route(apix.EffectMutation, "DELETE", base+"/{task_id}", apix.BodyNone, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			err := store.DeleteStage(ctx, c, in.Path("task_id"))
			return apix.Output{Body: Document{"status": "ok"}}, err
		}),
		route(apix.EffectMutation, "PATCH", base+"/batch-scores", 1<<20, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			scores, err := scoreBody(in.Body)
			if err != nil {
				return apix.Output{}, err
			}
			err = store.Scores(ctx, c, scores)
			return apix.Output{Body: Document{"status": "ok"}}, err
		}),
	}
	for i := range routes {
		routes[i].Policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Unit{Name: "staged-writes", Routes: routes, Reasons: []apix.Reason{"promotion_failed", "deletion_check_failed", "task_scan_limit"}}
}

func stageBody(body []byte) (Document, error) {
	d, err := inventoryFields(body)
	if err != nil {
		return nil, err
	}
	var issues validation
	if _, ok := d["description"]; !ok {
		issues.add("body", "description", "missing", "Field required", d)
	} else if desc, ok := d["description"].(string); ok {
		issues.length("body", "description", desc, 5000)
	} else {
		issues.add("body", "description", "string_type", "Input should be a valid string", d["description"])
	}
	issues.stageDeadline(d)
	for _, key := range []string{"source", "priority", "metadata", "category"} {
		if _, ok := d[key].(string); !ok && d[key] != nil {
			issues.add("body", key, "string_type", "Input should be a valid string", d[key])
		}
	}
	if raw := d["relevance_score"]; raw != nil {
		n, kind := bodyInt(raw)
		d["relevance_score"] = int64(issues.boundedInt("body", "relevance_score", raw, n, kind, 0, 1000))
	}
	if len(issues) > 0 {
		return nil, stageInvalid(issues)
	}
	return d, nil
}

func scoreBody(body []byte) ([]Score, error) {
	d, err := inventoryFields(body)
	if err != nil {
		return nil, err
	}
	raw, present := d["scores"]
	entries, ok := raw.([]any)
	var issues validation
	switch {
	case !present:
		issues.add("body", "scores", "missing", "Field required", d)
	case !ok:
		issues.add("body", "scores", "list_type", "Input should be a valid list", raw)
	case len(entries) > 500:
		issues.add("body", "scores", "too_long", fmt.Sprintf("List should have at most 500 items after validation, not %d", len(entries)), raw)
	}
	if len(issues) > 0 {
		return nil, stageInvalid(issues)
	}
	scores := make([]Score, 0, len(entries))
	for i, v := range entries {
		score, errors := scoreEntry(v)
		for _, issue := range errors {
			issue.Loc = append([]any{"body", "scores", i}, issue.Loc[1:]...)
			issues = append(issues, issue)
		}
		scores = append(scores, score)
	}
	if len(issues) > 0 {
		return nil, stageInvalid(issues)
	}
	return scores, nil
}

func scoreEntry(value any) (Score, validation) {
	d := nested(value)
	var issues validation
	if d == nil {
		issues.add("body", "", "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", value)
		return Score{}, issues
	}
	id, ok := d["id"].(string)
	_, present := d["id"]
	switch {
	case !present:
		issues.add("body", "id", "missing", "Field required", d)
	case !ok:
		issues.add("body", "id", "string_type", "Input should be a valid string", d["id"])
	case id == "":
		issues.add("body", "id", "string_too_short", "String should have at least 1 character", id)
	case strings.Contains(id, "/"):
		issues.add("body", "id", "value_error", "Value error, id must be a single document ID", id)
	}
	raw, present := d["relevance_score"]
	if !present {
		issues.add("body", "relevance_score", "missing", "Field required", d)
		return Score{}, issues
	}
	n, kind := bodyInt(raw)
	score := issues.boundedInt("body", "relevance_score", raw, n, kind, 0, 1000)
	return Score{id, int64(score)}, issues
}

func stageInvalid(issues validation) error {
	for i, issue := range issues {
		switch issue.Type {
		case "string_too_short":
			issues[i].Context = Document{"min_length": 1}
		case "string_too_long":
			issues[i].Context = Document{"max_length": 5000}
		case "value_error":
			issues[i].Context = Document{"error": Document{}}
		case "datetime_from_date_parsing":
			issues[i].Context = Document{"error": strings.TrimPrefix(issue.Msg, "Input should be a valid datetime or date, ")}
		case "too_long":
			entries, ok := issue.Input.([]any)
			if ok {
				issues[i].Context = Document{"field_type": "List", "max_length": 500, "actual_length": len(entries)}
			}
		}
	}
	return apix.Invalid(issues...)
}

// The identity digest distinguishes a naive date from an explicit UTC instant.
// Both become UTC timestamps when the legacy row becomes a Candidate.
func stageDue(raw any) (time.Time, bool, string) {
	value, ok := raw.(string)
	if n, number := raw.(json.Number); number {
		value = n.String()
	} else if !ok {
		return time.Time{}, false, ""
	}
	if n, err := strconv.ParseFloat(value, 64); err == nil && !math.IsNaN(n) && !math.IsInf(n, 0) {
		for math.Abs(n) > 2e10 {
			n /= 1000
		}
		return time.UnixMicro(int64(math.Round(n * 1e6))).UTC(), false, ""
	}
	normalized := strings.Replace(value, " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
		if at, err := time.Parse(layout, normalized); err == nil {
			return at.Truncate(time.Microsecond), !strings.Contains(layout, "Z"), ""
		}
	}
	return time.Time{}, false, stageDateError(value)
}

func stageDateError(value string) string {
	if len(value) < 10 {
		return "input is too short"
	}
	if _, err := strconv.Atoi(value[:4]); err != nil {
		return "invalid character in year"
	}
	if month, err := strconv.Atoi(value[5:7]); err == nil && (month < 1 || month > 12) {
		return "month value is outside expected range of 1-12"
	}
	if _, err := time.Parse(time.DateOnly, value[:10]); err != nil {
		return "day value is outside expected range"
	}
	return "unexpected extra characters at the end of the input"
}

func (issues *validation) stageDeadline(d Document) {
	delete(d, "due_iso")
	if raw := d["due_at"]; raw != nil {
		parsed, naive, problem := stageDue(raw)
		switch {
		case problem != "":
			issues.add("body", "due_at", "datetime_from_date_parsing", "Input should be a valid datetime or date, "+problem, raw)
		case parsed.IsZero():
			issues.add("body", "due_at", "datetime_type", "Input should be a valid datetime", raw)
		default:
			d["due_at"] = parsed
			layout := "2006-01-02T15:04:05"
			if parsed.Nanosecond() != 0 {
				layout += ".000000"
			}
			if !naive {
				layout += "-07:00"
			}
			d["due_iso"] = parsed.Format(layout)
		}
	}
}
