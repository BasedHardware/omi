package updates

import (
	"bytes"
	"encoding/json"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type previewWrite struct {
	fields   object
	expected *int64
	slug     string
}

func previewInput(in apix.Input) (previewWrite, *apix.Error) { return decodePreviewWrite(in) }

func publisherBody(in apix.Input, issues ...apix.Issue) (object, *apix.Error) {
	var value any
	if len(in.Body) > 0 {
		media, _, _ := strings.Cut(in.Header("Content-Type"), ";")
		kind, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
		if media != "" && (kind != "application" || (sub != "json" && !strings.HasSuffix(sub, "+json"))) {
			value = string(in.Body)
		} else {
			decoder := json.NewDecoder(bytes.NewReader(bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})))
			decoder.UseNumber()
			if decoder.Decode(&value) != nil {
				return nil, apix.BadJSON(0)
			}
		}
	}
	if value == nil {
		return nil, apix.Invalid(append(issues, apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})...)
	}
	fields, ok := value.(object)
	if !ok {
		return nil, apix.Invalid(append(issues, apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: value})...)
	}
	return fields, nil
}

func decodePreviewWrite(in apix.Input, issues ...apix.Issue) (previewWrite, *apix.Error) {
	var req previewWrite
	fields, problem := publisherBody(in, issues...)
	if problem != nil {
		return req, problem
	}
	req.slug = in.Path("slug")
	if req.slug == "" {
		req.fields, issues = previewFields(fields, issues)
	}
	v, exists := fields["expected_generation"]
	if req.slug != "" && !exists {
		issues = append(issues, missingPublisherField(fields, "expected_generation"))
	} else if req.slug != "" || v != nil {
		var issue *apix.Issue
		req.expected, issue = previewExpected(v)
		if issue != nil {
			issues = append(issues, *issue)
		}
	}
	if len(issues) > 0 {
		return req, apix.Invalid(issues...)
	}
	return req, nil
}

func previewExpected(value any) (*int64, *apix.Issue) {
	loc := []any{"body", "expected_generation"}
	var n int64
	switch x := value.(type) {
	case bool:
		if x {
			n = 1
		}
	case json.Number:
		i, err := x.Int64()
		if err != nil {
			f, e := x.Float64()
			if e != nil || math.Trunc(f) != f || f >= math.MaxInt64 || f < math.MinInt64 {
				return nil, &apix.Issue{Type: "int_from_float", Loc: loc, Msg: "Input should be a valid integer, got a number with a fractional part", Input: x}
			}
			i = int64(f)
		}
		n = i
	case string:
		i, problems := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{x} }}, "expected_generation")
		if len(problems) > 0 {
			problems[0].Loc = loc
			return nil, &problems[0]
		}
		n = int64(i)
	default:
		return nil, &apix.Issue{Type: "int_type", Loc: loc, Msg: "Input should be a valid integer", Input: value}
	}
	if n < 0 {
		return nil, &apix.Issue{Type: "greater_than_equal", Loc: loc, Msg: "Input should be greater than or equal to 0", Input: value, Context: object{"ge": 0}}
	}
	return &n, nil
}

func missingPublisherField(fields object, key string) apix.Issue {
	return apix.Issue{Type: "missing", Loc: []any{"body", key}, Msg: "Field required", Input: fields}
}
func previewFields(fields object, issues []apix.Issue) (object, []apix.Issue) {
	result := object{}
	for _, key := range []string{"slug", "source_sha", "dmg_url", "dmg_sha256", "app_name", "bundle_id", "url_scheme", "built_at", "signer", "notarization", "notes", "backend_url"} {
		v, exists := fields[key]
		if v == nil && (key == "notes" || key == "backend_url") {
			continue
		}
		if !exists {
			issues = append(issues, missingPublisherField(fields, key))
		} else if s, valid := v.(string); valid {
			result[key] = s
		} else {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", key}, Msg: "Input should be a valid string", Input: v})
		}
	}
	return result, issues
}
