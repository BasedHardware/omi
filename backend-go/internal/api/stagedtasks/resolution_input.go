package stagedtasks

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodeResolution(in apix.Input, status TerminalStatus) (Resolution, []apix.Issue, error) {
	request := Resolution{CandidateID: in.Path("candidate_id"), Status: status}
	generation, issues := decisionHeader(in)
	request.Generation = generation
	reason, bodyIssues, err := decodeResolutionReason(in.Body)
	request.Reason = reason
	if err != nil {
		return request, nil, err
	}
	return request, append(issues, bodyIssues...), nil
}

func resolutionFields(body []byte) (map[string]any, []apix.Issue, error) {
	var value any
	if len(body) != 0 {
		decoder := json.NewDecoder(bytes.NewReader(body))
		decoder.UseNumber()
		if err := decoder.Decode(&value); err != nil || !json.Valid(body) {
			offset := len(body)
			if syntax, ok := errors.AsType[*json.SyntaxError](json.Unmarshal(body, &value)); ok &&
				syntax.Error() != "unexpected end of JSON input" {
				offset = int(syntax.Offset) - 1
			}
			return nil, nil, apix.BadJSON(int64(utf8.RuneCount(body[:offset])))
		}
	}
	if value == nil {
		return nil, []apix.Issue{{Type: "missing", Loc: []any{"body"}, Msg: "Field required"}}, nil
	}
	fields, ok := value.(map[string]any)
	if !ok {
		return nil, []apix.Issue{{Type: "model_attributes_type", Loc: []any{"body"},
			Msg: "Input should be a valid dictionary or object to extract fields from", Input: value}}, nil
	}
	return fields, nil, nil
}

func decodeResolutionReason(body []byte) (string, []apix.Issue, error) {
	fields, issues, err := resolutionFields(body)
	if len(issues) != 0 || err != nil {
		return "", issues, err
	}
	var reason string
	if raw := fields["reason"]; raw != nil {
		switch text, ok := raw.(string); {
		case !ok:
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "reason"}, Msg: "Input should be a valid string", Input: raw})
		case utf8.RuneCountInString(text) > 64:
			issues = append(issues, apix.Issue{Type: "string_too_long", Loc: []any{"body", "reason"}, Msg: "String should have at most 64 characters", Context: map[string]any{"max_length": 64}, Input: raw})
		default:
			reason = text
		}
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	if _, err := decoder.Token(); err != nil {
		return "", nil, err
	}
	for decoder.More() {
		key, err := decoder.Token()
		if err != nil {
			return "", nil, err
		}
		var raw json.RawMessage
		if err := decoder.Decode(&raw); err != nil {
			return "", nil, err
		}
		if name, ok := key.(string); ok && name != "reason" {
			if input, exists := fields[name]; exists {
				issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: input})
				delete(fields, name)
			}
		}
	}
	return reason, issues, nil
}

func decisionHeader(in apix.Input) (int64, []apix.Issue) {
	var result int64
	var issues []apix.Issue
	values := in.HeaderValues(generationHeader)
	if len(values) == 0 {
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"header", "X-Account-Generation"}, Msg: "Field required"})
	} else {
		generation, kind, message := resolutionGeneration(generationText(values[0]))
		result = generation
		if kind != "" {
			issues = append(issues, apix.Issue{Type: kind, Loc: []any{"header", "X-Account-Generation"}, Msg: message, Input: generationText(values[0])})
			if kind == "greater_than_equal" {
				issues[len(issues)-1].Context = map[string]any{"ge": 0}
			}
		}
	}
	return result, issues
}

// Starlette decodes raw HTTP header bytes as Latin-1.
func generationText(raw string) string {
	var b strings.Builder
	for i := range len(raw) {
		b.WriteRune(rune(raw[i]))
	}
	return b.String()
}
