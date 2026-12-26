package updates

import (
	"bytes"
	"encoding/json"
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type controlRequest struct {
	fields    object
	tag, slug string
	enabled   bool
	expected  *int64
}

func controlBody(path string, header ...apix.Issue) func(apix.Input) (controlRequest, *apix.Error) {
	return func(in apix.Input) (controlRequest, *apix.Error) {
		var req controlRequest
		var raw any
		dec := json.NewDecoder(bytes.NewReader(in.Body))
		dec.UseNumber()
		if len(in.Body) > 0 && dec.Decode(&raw) != nil {
			return req, apix.BadJSON(0)
		}
		if raw == nil {
			return req, apix.Invalid(append(header, apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})...)
		}
		fields, ok := raw.(object)
		if !ok {
			return req, apix.Invalid(append(header, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: raw})...)
		}
		req.fields = fields
		var issues []apix.Issue
		switch path {
		case incidentPath:
			issues = req.incident(in.Body)
		case stablePath:
			issues = req.stable(in.Body)
		case candidatePath, reservePath, admissionPath:
			issues = req.betaFields(path, in.Body)
		case publishPath, delistPath:
			issues = req.preview(path, in)
		}
		if len(header)+len(issues) > 0 {
			return req, apix.Invalid(append(header, issues...)...)
		}
		return req, nil
	}
}

func missingField(fields object, key string) apix.Issue {
	return apix.Issue{Type: "missing", Loc: []any{"body", key}, Msg: "Field required", Input: fields}
}

func (r *controlRequest) betaFields(path string, body []byte) []apix.Issue {
	key := "tag"
	if path == admissionPath {
		key = "promotion_enabled"
	}
	v, found := r.fields[key]
	var issues []apix.Issue
	loc := []any{"body", key}
	if !found {
		issues = append(issues, missingField(r.fields, key))
	} else if path == admissionPath {
		if b, ok := v.(bool); ok {
			r.enabled = b
		} else {
			issues = append(issues, apix.Issue{Type: "bool_type", Loc: loc, Msg: "Input should be a valid boolean", Input: v})
		}
	} else if tag, ok := v.(string); !ok {
		issues = append(issues, apix.Issue{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: v})
	} else if !rules.CandidateTag(tag) {
		const pattern = `^v[0-9]+\.[0-9]+\.[0-9]+\+[1-9][0-9]*-macos$`
		issues = append(issues, apix.Issue{Type: "string_pattern_mismatch", Loc: loc, Msg: "String should match pattern '" + pattern + "'", Input: v, Context: object{"pattern": pattern}})
	} else {
		r.tag = tag
	}
	if len(r.fields) > 1 || !found {
		issues = append(issues, extraFields(body, r.fields, key)...)

	}
	return issues
}

func previewFields(fields object) []apix.Issue {
	var issues []apix.Issue
	for _, key := range []string{"slug", "source_sha", "dmg_url", "dmg_sha256", "app_name", "bundle_id", "url_scheme", "built_at", "signer", "notarization", "notes", "backend_url"} {
		v, ok := fields[key]
		if (key == "notes" || key == "backend_url") && v == nil {
			continue
		}
		if !ok {
			issues = append(issues, missingField(fields, key))
		} else if _, valid := v.(string); !valid {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", key}, Msg: "Input should be a valid string", Input: v})
		}
	}
	return issues
}

func decodeGeneration(v any) (*int64, *apix.Issue) {
	issue := apix.Issue{Type: "int_type", Loc: []any{"body", "expected_generation"}, Msg: "Input should be a valid integer", Input: v}
	var n int64
	switch x := v.(type) {
	case bool:
		if x {
			n = 1
		}
	case json.Number:
		var err error
		n, err = x.Int64()
		if err != nil {
			f, err := x.Float64()
			if err != nil || math.Trunc(f) != f || f >= math.MaxInt64 {
				issue.Type = "int_from_float"
				issue.Msg += ", got a number with a fractional part"
				return nil, &issue
			}
			n = int64(f)
		}
	case string:
		i, issues := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{x} }}, "expected_generation")
		if len(issues) > 0 {
			issues[0].Loc = issue.Loc
			return nil, &issues[0]
		}
		n = int64(i)
	default:
		return nil, &issue
	}
	if n < 0 {
		issue.Type = "greater_than_equal"
		issue.Msg = "Input should be greater than or equal to 0"
		issue.Context = object{"ge": 0}
		return nil, &issue
	}
	return &n, nil
}

func (r *controlRequest) preview(path string, in apix.Input) []apix.Issue {
	fields := r.fields
	var issues []apix.Issue
	if path == publishPath {
		issues = previewFields(fields)
	} else {
		r.slug = in.Path("slug")
	}
	if v, exists := fields["expected_generation"]; path == delistPath && !exists {
		issues = append(issues, missingField(fields, "expected_generation"))
	} else if path == delistPath || v != nil {
		var issue *apix.Issue
		r.expected, issue = decodeGeneration(v)
		if issue != nil {
			issues = append(issues, *issue)
		}
	}
	return issues
}

func extraFields(body []byte, fields object, keys ...string) []apix.Issue {
	var issues []apix.Issue
	dec := json.NewDecoder(bytes.NewReader(body))
	if _, err := dec.Token(); err != nil {
		return issues
	}
	seen := map[string]bool{}
	for dec.More() {
		tok, err := dec.Token()
		if err != nil || dec.Decode(new(json.RawMessage)) != nil {
			break
		}
		name, ok := tok.(string)
		if ok && !slices.Contains(keys, name) && !seen[name] {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: fields[name]})
			seen[name] = true
		}
	}
	return issues
}
