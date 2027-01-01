package integrationsstore

import (
	"bytes"
	"encoding/json"
	"errors"
	"math"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodeSearch(in apix.Input) (appRequest[searchRequest], *apix.Error) {
	maxSeg, issues := queryInt(in, "max_transcript_segments", 100, -1, 1000)
	raw := bytes.TrimSpace(in.Body)
	if len(raw) == 0 || bytes.Equal(raw, []byte("null")) {
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
		return appInput(in, searchRequest{}, issues)
	}
	var input any
	if err := json.Unmarshal(raw, &input); err != nil {
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
			return appRequest[searchRequest]{}, apix.BadJSON(max(0, syntax.Offset-1))
		}
		return appRequest[searchRequest]{}, apix.BadJSON(0)
	}
	body, ok := input.(map[string]any)
	if !ok {
		return appRequest[searchRequest]{}, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"},
			Msg: "Input should be a valid dictionary or object to extract fields from", Input: input})
	}
	q, bodyIssues := searchQuery(body)
	q.maxSegments = maxSeg
	return appInput(in, q, append(issues, bodyIssues...))
}

func searchQuery(body map[string]any) (searchRequest, []apix.Issue) {
	out := searchRequest{IncludeDiscarded: true}
	var issues []apix.Issue
	for _, field := range []struct {
		name   string
		dest   *string
		nullOK bool
	}{{"query", &out.Query, false}, {"start_date", &out.start, true}, {"end_date", &out.end, true}} {
		raw, exists := body[field.name]
		if !exists || raw == nil && field.nullOK {
			continue
		}
		if value, ok := raw.(string); ok {
			*field.dest = value
		} else {
			issues = append(issues, issue("body", field.name, "string_type", "Input should be a valid string", raw))
		}
	}
	out.Query = strings.TrimSpace(out.Query)
	page, pageIssues := searchInt(body["page"], "page", 1, math.MaxInt)
	perPage, sizeIssues := searchInt(body["per_page"], "per_page", 10, 250)
	out.Page, out.PerPage = page, perPage
	issues = append(append(issues, pageIssues...), sizeIssues...)
	if raw, exists := body["include_discarded"]; exists {
		flag, valid := storedBool(raw)
		out.IncludeDiscarded = flag
		if raw != nil && !valid {
			issues = append(issues, issue("body", "include_discarded", "bool_parsing", "Input should be a valid boolean, unable to interpret input", raw))
		}
	}
	// SearchRequest validates speaker_id even though the integration router
	// does not forward it to the search provider.
	if raw := body["speaker_id"]; raw != nil {
		if _, ok := raw.(string); !ok {
			issues = append(issues, issue("body", "speaker_id", "string_type", "Input should be a valid string", raw))
		}
	}
	return out, issues
}

func searchInt(raw any, name string, fallback, upper int) (int, []apix.Issue) {
	if raw == nil {
		return fallback, nil
	}
	parsed := integer(raw)
	if parsed == nil {
		return 0, []apix.Issue{issue("body", name, "int_parsing", "Input should be a valid integer", raw)}
	}
	if *parsed == 0 {
		return fallback, nil
	}
	return max(1, min(int(*parsed), upper)), nil
}
