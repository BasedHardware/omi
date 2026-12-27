package stagedtasks

import (
	"bytes"
	"context"
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AcceptanceRoute stays replay-only until post-commit device reminders are available.
func AcceptanceRoute(store CandidateCreator) apix.Route {
	r := route(apix.EffectMutation, "POST", "/v1/candidates/{candidate_id}/accept", 1<<20, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		gen, issues := decisionHeader(in)
		selected, bodyIssues, err := summarySelection(in.Body)
		if err != nil {
			return apix.Output{}, err
		}
		if issues = append(issues, bodyIssues...); len(issues) > 0 {
			return apix.Output{}, apix.Invalid(issues...)
		}
		result, err := store.AcceptCandidate(ctx, c, gen, in.Path("candidate_id"), selected)
		return apix.Output{Body: result}, resolutionError(err)
	})
	r.Policy.Headers = []string{generationHeader}
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	r.Policy.AuthActivity = apix.AuthWithActivityHooks
	return r
}

func summarySelection(body []byte) (Document, validation, error) {
	if len(body) == 0 || bytes.Equal(bytes.TrimSpace(body), []byte("null")) {
		return nil, nil, nil
	}
	d, issues, err := resolutionFields(body)
	if err != nil || len(issues) > 0 {
		return nil, issues, err
	}
	selected := nested(d["summary_item"])
	var problems validation
	if selected != nil {
		problems = summaryIssues(selected)
		for i, v := range problems {
			problems[i].Loc = append([]any{"body", "summary_item"}, v.Loc[1:]...)
		}
	} else if d["summary_item"] != nil {
		problems.add("body", "summary_item", "model_attributes_type", "Input should be a valid dictionary or object to extract fields from", d["summary_item"])
	}
	for _, key := range slices.Sorted(maps.Keys(d)) {
		if key != "summary_item" {
			problems.add("body", key, "extra_forbidden", "Extra inputs are not permitted", d[key])
		}
	}
	return selected, problems, nil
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
