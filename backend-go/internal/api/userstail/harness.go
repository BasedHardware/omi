package userstail

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// FixtureStore serves only the local and offline bundles.
type FixtureStore interface {
	SeedSummary(context.Context, apix.Call, string, object) error
	ChatFixture(context.Context, apix.Call, string, int64, time.Time) (object, error)
}

type summarySeed struct {
	date, headline, overview string
	memories                 []object
}

// HarnessUnit repeats the Python runtime check before any fixture operation.
func HarnessUnit(stage string, store FixtureStore, clk clock.Clock) apix.Unit {
	policy := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, AuthActivity: apix.AuthWithActivityHooks, Deletion: apix.GateEnforced, Effect: apix.EffectMutation, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainMemories, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: 1 << 20, JSONBody: true}
	enabled := stage == "local" || stage == "offline"
	handler := apix.Typed(func(in input) (summarySeed, *apix.Error) {
		if !enabled {
			return summarySeed{}, Refuse(404, "Not found")
		}
		return decodeSummary(in)
	}, func(ctx context.Context, c call, q summarySeed) (output, error) {
		return q.seed(ctx, c, store, clk.Now().UTC())
	}, func(out output) output { return out })
	routes := []apix.Route{route("POST", "/v1/dev-harness/daily-summary/seed", policy, handler)}
	policy.DataDomain = apix.DomainConversations
	for _, op := range []string{"prepare", "advance-clock", "snapshot"} {
		method := "POST"
		if op == "snapshot" {
			method = "GET"
			policy.MaxBodyBytes = apix.BodyNone
			policy.JSONBody = false
			policy.Effect = apix.EffectPureRead
		}
		routes = append(routes, route(method, "/v1/dev-harness/chat-first/"+op, policy, chatFixture(op, enabled, store, clk)))
	}
	return apix.Unit{Name: "dev-harness", Reasons: []apix.Reason{"tail_refusal"}, Routes: routes}
}

func decodeSummary(in input) (summarySeed, *apix.Error) {
	var raw any
	var q summarySeed
	if len(in.Body) > 0 {
		if err := json.Unmarshal(in.Body, &raw); err != nil {
			return q, apix.BadJSON(0)
		}
	}
	if raw == nil {
		return q, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	fields, ok := raw.(object)
	if !ok {
		return q, apix.Invalid(modelIssue([]any{"body"}, raw))
	}
	var issues []apix.Issue
	q.memories, issues = seedMemories(fields)
	for _, f := range []struct {
		name, defaultText string
		dst               *string
	}{
		{"date", "", &q.date}, {"headline", "Your day in review", &q.headline}, {"overview", "A hermetic fixture day for the memory review card.", &q.overview},
	} {
		v, present := fields[f.name]
		if !present || f.name == "date" && v == nil {
			*f.dst = f.defaultText
			continue
		}
		if str, valid := v.(string); valid {
			*f.dst = str
			if f.name == "date" && str == "" {
				q.date = "invalid"
			}
		} else {
			issues = append(issues, seedStringIssue([]any{"body", f.name}, v))
		}
	}
	if len(issues) > 0 {
		return q, apix.Invalid(issues...)
	}
	return q, nil
}

func modelIssue(loc []any, v any) apix.Issue {
	return apix.Issue{Type: "model_attributes_type", Loc: loc, Msg: "Input should be a valid dictionary or object to extract fields from", Input: v}
}

func seedStringIssue(loc []any, v any) apix.Issue {
	return apix.Issue{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: v}
}

func seedMemories(fields object) ([]object, []apix.Issue) {
	v, present := fields["memories"]
	if !present {
		return nil, nil
	}
	rows, ok := v.([]any)
	if !ok {
		return nil, []apix.Issue{{Type: "list_type", Loc: []any{"body", "memories"}, Msg: "Input should be a valid list", Input: v}}
	}
	var issues []apix.Issue
	result := make([]object, len(rows))
	for i, raw := range rows {
		row, valid := raw.(object)
		if !valid {
			issues = append(issues, modelIssue([]any{"body", "memories", i}, raw))
			continue
		}
		result[i] = object{}
		for _, key := range []string{"memory_id", "content", "category"} {
			loc := []any{"body", "memories", i, key}
			field, exists := row[key]
			text, isString := field.(string)
			switch {
			case !exists && key == "category":
				result[i][key] = ""
			case !exists:
				issues = append(issues, apix.Issue{Type: "missing", Loc: loc, Msg: "Field required", Input: row})
			case !isString:
				issues = append(issues, seedStringIssue(loc, field))
			default:
				result[i][key] = strings.TrimSpace(text)
			}
		}
	}
	return result, issues
}

func (q summarySeed) seed(ctx context.Context, c call, store FixtureStore, now time.Time) (output, error) {
	if len(q.memories) == 0 {
		return output{}, Refuse(400, "At least one fixture memory is required")
	}
	if len(q.memories) > 8 {
		return output{}, Refuse(400, "At most 8 fixture memories")
	}
	day := now
	if q.date != "" {
		stamp, err := time.Parse("2006-1-2", q.date)
		if err != nil || stamp.Year() == 0 {
			return output{}, Refuse(400, "Invalid date format. Use YYYY-MM-DD")
		}
		day = stamp
	}
	for _, row := range q.memories {
		content, ok := row["content"].(string)
		if !ok || content == "" || row["memory_id"] == "" {
			return output{}, Refuse(400, "Every fixture memory needs a memory_id and content")
		}
		chars := []rune(content)
		row["content"] = string(chars[:min(400, len(chars))])
		row["captured_at"] = now.Format(time.RFC3339)
		if now.Nanosecond() != 0 {
			row["captured_at"] = now.Format("2006-01-02T15:04:05.000000Z")
		}
	}
	date := day.Format(time.DateOnly)
	id := "dev-harness-daily-summary-" + date
	doc := object{"id": id, "date": date, "created_at": now, "headline": q.headline, "overview": q.overview, "day_emoji": "🧪", "highlights": []any{}, "action_items": []any{}, "memories_learned": q.memories}
	if err := store.SeedSummary(ctx, c, id, doc); err != nil {
		return output{}, err
	}
	return output{Body: object{"status": "ok", "summary_id": id, "date": date, "memories_learned": len(q.memories)}}, nil
}
