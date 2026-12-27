package stagedtasks

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CandidateCreator writes the authenticated owner's proposal and idempotency receipt.
type CandidateCreator interface {
	CreateCandidate(context.Context, apix.Call, int64, string, Document) (Document, error)
	PrepareSummary(context.Context, apix.Call, int64, string, Document) (Document, error)
	AcceptCandidate(context.Context, apix.Call, int64, string, Document) (Document, error)
}

// CreateUnit keeps candidate admission separate from the read selection.
func CreateUnit(store CandidateCreator) apix.Unit {
	return apix.Unit{Name: "candidate-create", Reasons: []apix.Reason{"candidate_resolution_conflict", "candidate_resolution_missing", "promotion_failed", "deletion_check_failed"}, Routes: []apix.Route{
		candidateRoute("/v1/candidates", proposalIssues, store.CreateCandidate),
		candidateRoute("/v1/candidates/from-conversation", summaryIssues, store.PrepareSummary),
		acceptanceRoute(store),
	}}
}

func candidateRoute(path string, validate func(Document) validation, create func(context.Context, apix.Call, int64, string, Document) (Document, error)) apix.Route {
	const keyName = "Idempotency-Key"
	r := route(apix.EffectMutation, "POST", path, 1<<20, func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		var issues validation
		key := ""
		if values := in.HeaderValues(keyName); len(values) == 0 {
			issues.add("header", keyName, "missing", "Field required", nil)
		} else {
			key = values[0]
			issues.length("header", keyName, key, 512)
		}
		var generation int64
		if values := in.HeaderValues(generationHeader); len(values) == 0 {
			issues.add("header", generationHeader, "missing", "Field required", nil)
		} else {
			n, kind, msg := resolutionGeneration(values[0])
			generation = n
			if kind != "" {
				issues.add("header", generationHeader, kind, msg, values[0])
			}
		}
		if path == "/v1/candidates/from-conversation" && len(issues) == 2 {
			slices.Reverse(issues)
		}
		d, bodyIssues, err := resolutionFields(in.Body)
		if err != nil {
			return apix.Output{}, err
		}
		issues = append(issues, bodyIssues...)
		if d != nil {
			issues = append(issues, validate(d)...)
		}
		if len(issues) != 0 {
			return apix.Output{}, apix.Invalid(issues...)
		}
		row, err := create(ctx, c, generation, key, d)
		return apix.Output{Body: row}, resolutionError(err)
	})
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	r.Policy.Headers = []string{keyName, generationHeader}
	r.Policy.AuthActivity = apix.AuthWithActivityHooks
	return r
}

func summaryIssues(d Document) validation {
	loc := []any{"body"}
	var issues validation
	for _, key := range []string{"conversation_id", "action_item_index", "expected_description"} {
		raw, ok := d[key]
		if !ok {
			issues.add("body", key, "missing", "Field required", d)
			continue
		}
		switch key {
		case "conversation_id":
			issues = append(issues, candidateString(d, key, loc, 128, true)...)
		case "expected_description":
			issues = append(issues, candidateString(d, key, loc, 4096, false)...)
		case "action_item_index":
			n, kind := bodyInt(raw)
			issues.boundedInt("body", key, raw, n, kind, 0, math.MaxInt)
			if kind == "" && n >= 0 {
				d[key] = n
			}
		}
	}
	for _, key := range slices.Sorted(maps.Keys(d)) {
		if key != "conversation_id" && key != "action_item_index" && key != "expected_description" {
			issues.add("body", key, "extra_forbidden", "Extra inputs are not permitted", d[key])
		}
	}
	return issues
}

func discriminator(d Document, loc []any, key, enum string, allowed ...string) validation {
	tag, exists := d[key]
	quoted := "'" + key + "'"
	issue := apix.Issue{Loc: loc, Input: d, Context: Document{"discriminator": quoted}}
	if !exists {
		issue.Type = "union_tag_not_found"
		issue.Msg = "Unable to extract tag using discriminator " + quoted
		return validation{issue}
	}
	if slices.Contains(allowed, text(tag)) {
		return nil
	}
	var names []string
	for _, name := range allowed {
		names = append(names, fmt.Sprintf("<%s.%s: '%s'>", enum, name, name))
	}
	tags := strings.Join(names, ", ")
	issue.Type = "union_tag_invalid"
	issue.Context["tag"] = fmt.Sprint(tag)
	issue.Context["expected_tags"] = tags
	issue.Msg = fmt.Sprintf("Input tag '%v' found using %s does not match any of the expected tags: %s", tag, quoted, tags)
	return validation{issue}
}

func proposalIssues(d Document) validation {
	loc := []any{"body"}
	if issues := discriminator(d, loc, "subject_kind", "CandidateSubjectKind", "task", "workstream"); len(issues) > 0 {
		return issues
	}
	loc = append(loc, d["subject_kind"])
	if d["subject_kind"] == "task" {
		if issues := discriminator(d, loc, "proposed_action", "CandidateAction", "create", "update", "complete", "cancel", "supersede"); len(issues) > 0 {
			return issues
		}
		loc = append(loc, d["proposed_action"])
	} else if _, present := d["proposed_action"]; !present {
		d["proposed_action"] = "create"
	}
	return checkFields(d, loc)
}

func checkFields(d Document, loc []any) validation {
	var issues validation
	allowed := []string{"subject_kind", "proposed_action", "capture_confidence", "ownership_confidence", "goal_id", "workstream_id", "evidence_refs", "source_surface", "compatibility", "reminder_origin"}
	required := []string{"capture_confidence", "ownership_confidence", "evidence_refs", "source_surface"}
	if d["subject_kind"] == "workstream" {
		required = append(required, "workstream_proposal")
	} else {
		if d["proposed_action"] != "create" {
			required = append(required, "task_id")
		}
		required = append(required, "task_change")
	}
	for _, key := range required {
		if _, ok := d[key]; !ok {
			issues = append(issues, apix.Issue{Type: "missing", Loc: append(slices.Clone(loc), key), Msg: "Field required", Input: d})
		}
	}
	for _, key := range []string{"capture_confidence", "ownership_confidence"} {
		if raw, ok := d[key]; ok {
			issues = append(issues, proposalNumber(d, key, raw, loc, true)...)
		}
	}
	issues = append(issues, proposalValues(d, loc)...)
	return append(issues, proposalExtras(d, loc, append(allowed, required...)...)...)
}

func proposalNumber(d Document, key string, raw any, loc []any, confidence bool) validation {
	issue := apix.Issue{Loc: append(slices.Clone(loc), key), Input: raw}
	var n float64
	var err error
	switch value := raw.(type) {
	case json.Number:
		n, err = value.Float64()
	case string:
		n, err = strconv.ParseFloat(strings.TrimSpace(value), 64)
	case bool:
		if value {
			n = 1
		}
	default:
		issue.Type = "float_type"
		issue.Msg = "Input should be a valid number"
		return validation{issue}
	}
	switch {
	case err != nil:
		issue.Type = "float_parsing"
		issue.Msg = "Input should be a valid number, unable to parse string as a number"
	case !confidence && (math.IsInf(n, 0) || math.IsNaN(n)):
		issue.Type = "finite_number"
		issue.Msg = "Input should be a finite number"
	case n < 0 || math.IsNaN(n):
		issue.Type = "greater_than_equal"
		issue.Msg = "Input should be greater than or equal to 0"
		issue.Context = Document{"ge": apix.Float(0)}
	case confidence && n > 1:
		issue.Type = "less_than_equal"
		issue.Msg = "Input should be less than or equal to 1"
		issue.Context = Document{"le": apix.Float(1)}
	default:
		d[key] = n
		return nil
	}
	return validation{issue}
}
