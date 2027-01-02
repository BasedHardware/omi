package speakers

import (
	"encoding/json"
	"errors"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type shownRequest struct {
	ids      []string
	setShown bool
}

type pinRequest struct {
	person string
	value  bool
}

func decodeShown(in apix.Input) (shownRequest, *apix.Error) {
	var input any
	if len(in.Body) == 0 {
		return shownRequest{}, apix.Invalid(issue("missing", "Field required", nil, "body"))
	}
	if err := json.Unmarshal(in.Body, &input); err != nil {
		offset := int64(len(in.Body))
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok && !strings.Contains(syntax.Error(), "unexpected end") {
			offset = syntax.Offset - 1
		}
		return shownRequest{}, apix.BadJSON(offset)
	}
	if input == nil {
		return shownRequest{}, apix.Invalid(issue("missing", "Field required", nil, "body"))
	}
	body, ok := input.(map[string]any)
	if !ok {
		return shownRequest{}, apix.Invalid(issue("model_attributes_type", "Input should be a valid dictionary or object to extract fields from", input, "body"))
	}
	req := shownRequest{setShown: true}
	var issues []apix.Issue
	if raw, exists := body["prompt_ids"]; exists {
		req.ids, issues = promptIDs(raw)
	}
	if raw, exists := body["set_shown"]; exists {
		value, kind := boolInput(raw)
		req.setShown = value
		if kind != "" {
			issues = append(issues, boolIssue(kind, raw, "body", "set_shown"))
		}
	}
	for _, name := range slices.Sorted(maps.Keys(body)) {
		if name != "prompt_ids" && name != "set_shown" {
			issues = append(issues, issue("extra_forbidden", "Extra inputs are not permitted", body[name], "body", name))
		}
	}
	if len(issues) > 0 {
		return shownRequest{}, apix.Invalid(issues...)
	}
	return req, nil
}

func promptIDs(input any) ([]string, []apix.Issue) {
	const maxIDs = 10
	values, ok := input.([]any)
	if !ok {
		return nil, []apix.Issue{issue("list_type", "Input should be a valid list", input, "body", "prompt_ids")}
	}
	if len(values) > maxIDs {
		e := issue("too_long", "List should have at most 10 items after validation, not "+strconv.Itoa(len(values)), input, "body", "prompt_ids")
		e.Context = map[string]any{"field_type": "List", "max_length": maxIDs, "actual_length": len(values)}
		return nil, []apix.Issue{e}
	}
	ids := make([]string, len(values))
	var issues []apix.Issue
	for i, value := range values {
		if id, ok := value.(string); ok {
			ids[i] = id
		} else {
			issues = append(issues, issue("string_type", "Input should be a valid string", value, "body", "prompt_ids", i))
		}
	}
	return ids, issues
}

func decodePin(in apix.Input) (pinRequest, *apix.Error) {
	values := in.Query("value")
	if len(values) == 0 {
		return pinRequest{}, apix.Invalid(issue("missing", "Field required", nil, "query", "value"))
	}
	raw := values[len(values)-1]
	value, kind := boolInput(raw)
	if kind != "" {
		return pinRequest{}, apix.Invalid(boolIssue(kind, raw, "query", "value"))
	}
	return pinRequest{person: in.Path("person_id"), value: value}, nil
}

func boolInput(input any) (bool, string) {
	switch value := input.(type) {
	case bool:
		return value, ""
	case string:
		switch strings.ToLower(value) {
		case "true", "1", "t", "on", "y", "yes":
			return true, ""
		case "false", "0", "f", "off", "n", "no":
			return false, ""
		}
		return false, "bool_parsing"
	case float64:
		if math.Trunc(value) != value {
			return false, "bool_type"
		}
		switch value {
		case 0:
			return false, ""
		case 1:
			return true, ""
		default:
			return false, "bool_parsing"
		}
	default:
		return false, "bool_type"
	}
}

func boolIssue(kind string, input any, where, name string) apix.Issue {
	msg := "Input should be a valid boolean"
	if kind == "bool_parsing" {
		msg += ", unable to interpret input"
	}
	return issue(kind, msg, input, where, name)
}

func issue(kind, msg string, value any, loc ...any) apix.Issue {
	return apix.Issue{Type: kind, Msg: msg, Loc: loc, Input: value}
}
