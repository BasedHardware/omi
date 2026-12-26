package userstail

import (
	"context"
	"encoding/json"
	"math"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

type chatRequest struct {
	scenario string
	seconds  int64
}

func chatFixture(op string, enabled bool, store FixtureStore, clk clock.Clock) apix.HandlerFunc {
	return apix.Typed(func(in input) (chatRequest, *apix.Error) {
		if !enabled {
			return chatRequest{}, Refuse(404, "Not found")
		}
		if op == "snapshot" {
			return chatRequest{}, nil
		}
		return decodeChat(op, in.Body)
	}, func(ctx context.Context, c call, q chatRequest) (output, error) {
		result, err := store.ChatFixture(ctx, c, q.scenario, q.seconds, clk.Now().UTC())
		return output{Body: result}, err
	}, func(out output) output { return out })
}

func decodeChat(op string, body []byte) (chatRequest, *apix.Error) {
	var raw any
	var q chatRequest
	if len(body) > 0 && json.Unmarshal(body, &raw) != nil {
		return q, apix.BadJSON(0)
	}
	if raw == nil {
		return q, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	fields, ok := raw.(object)
	if !ok {
		return q, apix.Invalid(modelIssue([]any{"body"}, raw))
	}
	key := "fixture_case"
	if op == "advance-clock" {
		key = "seconds"
	}
	v, exists := fields[key]
	issue := apix.Issue{Loc: []any{"body", key}, Input: v}
	switch {
	case !exists:
		issue.Type, issue.Msg, issue.Input = "missing", "Field required", fields
	case key == "seconds":
		q.seconds = seconds(v, &issue)
	default:
		if name, valid := v.(string); valid {
			q.scenario = name
		}
		switch q.scenario {
		case "enabled", "question", "disabled_control", "unreachable_control", "cold_start":
		default:
			const allowed = "'enabled', 'question', 'disabled_control', 'unreachable_control' or 'cold_start'"
			issue.Type, issue.Msg, issue.Context = "enum", "Input should be "+allowed, object{"expected": allowed}
		}
	}
	var issues []apix.Issue
	if issue.Type != "" {
		issues = append(issues, issue)
	}
	if err := extraFields(body, key, issues); err != nil {
		return q, err
	}
	return q, nil
}

func extraFields(body []byte, key string, issues []apix.Issue) *apix.Error {
	dec := json.NewDecoder(strings.NewReader(string(body)))
	if _, err := dec.Token(); err != nil {
		return apix.BadJSON(dec.InputOffset())
	}
	for dec.More() {
		name, err := dec.Token()
		if err != nil {
			return apix.BadJSON(dec.InputOffset())
		}
		var extra any
		if err := dec.Decode(&extra); err != nil {
			return apix.BadJSON(dec.InputOffset())
		}
		if name != key {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: extra})
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	return nil
}

func seconds(v any, issue *apix.Issue) int64 {
	var n float64
	switch x := v.(type) {
	case float64:
		n = x
		if math.Trunc(n) != n {
			issue.Type, issue.Msg = "int_from_float", "Input should be a valid integer, got a number with a fractional part"
			return 0
		}
	case bool:
		if x {
			n = 1
		}
	case string:
		raw, frac, _ := strings.Cut(strings.TrimSpace(x), ".")
		i, err := strconv.ParseInt(raw, 10, 64)
		if err != nil || strings.Trim(frac, "0") != "" {
			issue.Type, issue.Msg = "int_parsing", "Input should be a valid integer, unable to parse string as an integer"
			return 0
		}
		n = float64(i)
	default:
		issue.Type, issue.Msg = "int_type", "Input should be a valid integer"
		return 0
	}
	if n < 1 {
		issue.Type, issue.Msg, issue.Context = "greater_than_equal", "Input should be greater than or equal to 1", object{"ge": 1}
	}
	if n > 172800 {
		issue.Type, issue.Msg, issue.Context = "less_than_equal", "Input should be less than or equal to 172800", object{"le": 172800}
	}
	return int64(n)
}
