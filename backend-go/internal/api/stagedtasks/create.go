package stagedtasks

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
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
			key = generationText(values[0])
			issues.length("header", keyName, key, 512)
		}
		generation, headerIssues := decisionHeader(in)
		issues = append(issues, headerIssues...)
		if path == "/v1/candidates/from-conversation" && len(issues) == 2 {
			slices.Reverse(issues)
		}
		d, bodyIssues, err := resolutionFields(in.Body)
		if err != nil {
			return apix.Output{}, err
		}
		issues = append(issues, bodyIssues...)
		if d != nil {
			problems := validate(d)
			if len(problems) > 0 {
				original, _, decodeErr := resolutionFields(in.Body)
				if decodeErr != nil {
					return apix.Output{}, decodeErr
				}
				originalInputs(problems, original)
				orderExtras(problems, in.Body)
			}
			issues = append(issues, problems...)
		}
		if len(issues) != 0 {
			return apix.Output{}, apix.Invalid(issues...)
		}
		row, err := create(ctx, c, generation, key, d)
		return apix.Output{Body: row}, createError(path, err)
	})
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	r.Policy.Headers = []string{keyName, generationHeader}
	r.Policy.AuthActivity = apix.AuthWithActivityHooks
	return r
}

// createError refuses a spent key with 422 on direct creation. That request can never succeed, and released Mac apps
// retry a 409 without end but drop the row after three 422s.
func createError(path string, err error) error {
	if conflict, ok := errors.AsType[ResolutionConflictError](err); ok && path == "/v1/candidates" {
		return &apix.Error{Status: 422, Reason: "candidate_resolution_conflict", Detail: conflict.Error()}
	}
	return resolutionError(err)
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
	tag = tagText(tag, false)
	issue.Context["tag"] = fmt.Sprint(tag)
	issue.Context["expected_tags"] = tags
	issue.Msg = fmt.Sprintf("Input tag '%v' found using %s does not match any of the expected tags: %s", tag, quoted, tags)
	return validation{issue}
}

func tagText(value any, quoted bool) string {
	switch v := value.(type) {
	case nil:
		return "None"
	case bool:
		if v {
			return "True"
		}
		return "False"
	case string:
		if !quoted {
			return v
		}
		q := strconv.Quote(v)
		if strings.Contains(v, "'") && !strings.Contains(v, `"`) {
			return q
		}
		return "'" + strings.ReplaceAll(strings.ReplaceAll(q[1:len(q)-1], `\"`, `"`), "'", `\'`) + "'"
	case []any:
		parts := make([]string, len(v))
		for i, item := range v {
			parts[i] = tagText(item, true)
		}
		return "[" + strings.Join(parts, ", ") + "]"
	case map[string]any:
		var parts []string
		for _, key := range slices.Sorted(maps.Keys(v)) {
			parts = append(parts, tagText(key, true)+": "+tagText(v[key], true))
		}
		return "{" + strings.Join(parts, ", ") + "}"
	default:
		return fmt.Sprint(v)
	}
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
	}
	return checkFields(d, loc)
}

// Pydantic includes the original object for missing fields and model errors,
// even when a sibling was coerced or a default was applied.
func originalInputs(issues validation, original Document) {
	for i, v := range issues {
		if v.Type != "missing" && v.Type != "value_error" {
			continue
		}
		loc := inputPath(v.Loc)
		if v.Type == "missing" {
			loc = loc[:len(loc)-1]
		}
		issues[i].Input = originalField(map[string]any(original), loc)
	}
}

func originalField(raw any, loc []any) any {
	for _, part := range loc {
		switch k := part.(type) {
		case string:
			raw = nested(raw)[k]
		case int:
			if refs, ok := raw.([]any); ok && k < len(refs) {
				raw = refs[k]
			}
		}
	}
	return raw
}

func requiredField(d Document, loc []any, key string) validation {
	if _, ok := d[key]; ok {
		return nil
	}
	return validation{{Type: "missing", Loc: append(slices.Clone(loc), key), Msg: "Field required", Input: d}}
}

func checkFields(d Document, loc []any) validation {
	var issues validation
	allowed := []string{"subject_kind", "proposed_action", "capture_confidence", "ownership_confidence", "goal_id", "workstream_id", "evidence_refs", "source_surface", "compatibility", "reminder_origin"}
	for _, key := range []string{"capture_confidence", "ownership_confidence"} {
		if raw, ok := d[key]; ok {
			issues = append(issues, proposalNumber(d, key, raw, loc, true)...)
		} else {
			issues = append(issues, requiredField(d, loc, key)...)
		}
	}
	issues = append(issues, proposalValues(d, loc)...)
	if d["subject_kind"] == "workstream" {
		allowed = append(allowed, "workstream_proposal")
		if _, present := d["proposed_action"]; !present {
			d["proposed_action"] = "create"
		} else if d["proposed_action"] != "create" {
			issues = append(issues, literalIssue(d, loc, "proposed_action", "<CandidateAction.create: 'create'>"))
		}
		if raw, ok := d["workstream_proposal"]; ok {
			issues = append(issues, proposalStream(raw, append(slices.Clone(loc), "workstream_proposal"))...)
		} else {
			issues = append(issues, requiredField(d, loc, "workstream_proposal")...)
		}
	} else {
		allowed = append(allowed, "task_change")
		if d["proposed_action"] != "create" {
			allowed = append(allowed, "task_id")
			issues = append(issues, requiredField(d, loc, "task_id")...)
			issues = append(issues, candidateString(d, "task_id", loc, 128, true)...)
		}
		where := append(slices.Clone(loc), "task_change")
		if raw, ok := d["task_change"]; !ok {
			issues = append(issues, requiredField(d, loc, "task_change")...)
		} else if change := nested(raw); change == nil {
			issues = append(issues, modelIssue(where, raw))
		} else {
			issues = append(issues, proposalTask(change, where, text(d["proposed_action"]))...)
		}
	}
	issues = append(issues, proposalExtras(d, loc, allowed...)...)
	if len(issues) == 0 && d["subject_kind"] == "task" {
		return proposalAction(d, nested(d["task_change"]), loc)
	}
	return issues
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
	case n < 0:
		issue.Type = "greater_than_equal"
		issue.Msg = "Input should be greater than or equal to 0"
		issue.Context = Document{"ge": apix.Float(0)}
	case confidence && (n > 1 || math.IsNaN(n)):
		issue.Type = "less_than_equal"
		issue.Msg = "Input should be less than or equal to 1"
		issue.Context = Document{"le": apix.Float(1)}
	default:
		d[key] = n
		return nil
	}
	return validation{issue}
}

func inputPath(loc []any) []any {
	path := loc[1:]
	if len(path) > 1 && path[0] == "task" {
		return path[2:]
	}
	if len(path) > 0 && path[0] == "workstream" {
		return path[1:]
	}
	return path
}

// Declared fields follow schema order. Pydantic appends extras at each
// level in request order, which is lost on decoding into a Go map.
func orderExtras(issues validation, body []byte) {
	var order map[string]map[string]int
	for i := 0; i < len(issues); {
		start := i
		i++
		if issues[start].Type != "extra_forbidden" {
			continue
		}
		loc := issues[start].Loc
		parent := loc[:len(loc)-1]
		for i < len(issues) && issues[i].Type == "extra_forbidden" && len(issues[i].Loc) == len(loc) && slices.Equal(parent, issues[i].Loc[:len(parent)]) {
			i++
		}
		if i == start+1 {
			continue
		}
		if order == nil {
			order = make(map[string]map[string]int)
			collectOrder(body, nil, order)
		}
		keys := order[fmt.Sprint(inputPath(parent))]
		slices.SortStableFunc(issues[start:i], func(a, b apix.Issue) int {
			return keys[text(a.Loc[len(parent)])] - keys[text(b.Loc[len(parent)])]
		})
	}
}

func collectOrder(raw []byte, path []any, order map[string]map[string]int) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	first, err := dec.Token()
	if err != nil {
		return
	}
	keys := make(map[string]int)
	order[fmt.Sprint(path)] = keys
	for i := 0; dec.More(); i++ {
		var child any = i
		if first == json.Delim('{') {
			key, e := dec.Token()
			if e != nil {
				return
			}
			child = key
			if _, ok := keys[text(key)]; !ok {
				keys[text(key)] = i
			}
		}
		var item json.RawMessage
		if dec.Decode(&item) != nil {
			return
		}
		if nestedCandidate(path, child) {
			collectOrder(item, append(path, child), order)
		}
	}
}

func nestedCandidate(path []any, child any) bool {
	switch child {
	case "task_change", "due", "reminder_origin", "compatibility", "workstream_proposal", "anchor_task", "evidence_refs":
		return len(path) < 3
	}
	return len(path) == 1 && path[0] == "evidence_refs"
}
