package updates

import (
	"context"
	"errors"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var (
	incidentTag = regexp.MustCompile(`^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$`)
	incidentURL = regexp.MustCompile(`^https://github\.com/BasedHardware/omi/(?:issues|discussions)/[1-9][0-9]*(?:[/?#].*)?$`)
	incidentRun = regexp.MustCompile(`^https://github\.com/BasedHardware/omi/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*$`)
)

func incidentText(fields object, key string, maxLen int) []apix.Issue {
	if issues := stringIssue(fields, key, key != "normal_path_unavailable", nil); len(issues) > 0 {
		return issues
	}
	value, ok := fields[key].(string)
	if !ok {
		return nil
	}
	issue := apix.Issue{Loc: []any{"body", key}, Input: value}
	switch {
	case value == "":
		issue.Type = "string_too_short"
		issue.Msg = "String should have at least 1 character"
		issue.Context = object{"min_length": 1}
	case utf8.RuneCountInString(value) > maxLen:
		issue.Type = "string_too_long"
		issue.Msg = "String should have at most " + strconv.Itoa(maxLen) + " characters"
		issue.Context = object{"max_length": maxLen}
	default:
		return nil
	}
	return []apix.Issue{issue}
}

func (r *controlRequest) incident(body []byte) []apix.Issue {
	f := r.fields
	var issues []apix.Issue
	if op, exists := f["operation"]; !exists {
		issues = append(issues, missingPublisherField(f, "operation"))
	} else if op != "rollback" && op != "rollout" {
		const expected = "'rollback' or 'rollout'"
		issues = append(issues, apix.Issue{Type: "literal_error", Msg: "Input should be " + expected, Loc: []any{"body", "operation"}, Context: object{"expected": expected}, Input: op})
	}
	for _, key := range []string{"current_release_id", "target_release_id"} {
		issues = append(issues, stringIssue(f, key, true, incidentTag)...)
	}
	if raw, exists := f["expected_generation"]; !exists {
		issues = append(issues, missingPublisherField(f, "expected_generation"))
	} else {
		var problem *apix.Issue
		r.expected, problem = previewExpected(raw)
		if problem != nil {
			issues = append(issues, *problem)
		}
	}
	issues = append(issues, incidentText(f, "actor", 128)...)
	issues = append(issues, incidentText(f, "reason", 1000)...)
	issues = append(issues, stringIssue(f, "incident_url", true, incidentURL)...)
	issues = append(issues, stringIssue(f, "request_id", true, incidentRun)...)
	issues = append(issues, incidentText(f, "normal_path_unavailable", 1000)...)
	return append(issues, extraFields(body, f, "operation", "current_release_id", "target_release_id", "expected_generation", "actor", "reason", "incident_url", "request_id", "normal_path_unavailable")...)
}

func (u control) breakglass(ctx context.Context, call apix.Call, r controlRequest) (object, error) {
	fields := r.fields
	target, ok := fields["target_release_id"].(string)
	if !ok {
		return nil, conflict(rules.RefusalParameter.Detail())
	}
	var m rules.Manifest
	if fields["operation"] == "rollout" {
		if fields["normal_path_unavailable"] == nil {
			return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Why normal Beta promotion cannot recover in time is required"}
		}
		m, ok = u.source.Emergency(ctx, call, target, u.now())
		if !ok {
			return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Emergency Beta candidate rejected"}
		}
	}
	for _, k := range []string{"actor", "reason", "normal_path_unavailable"} {
		if k == "normal_path_unavailable" && fields["operation"] == "rollback" {
			continue
		}
		if text, valid := fields[k].(string); !valid || strings.TrimSpace(text) != text {
			return nil, conflict(rules.RefusalParameter.Detail())
		}
	}
	if fields["normal_path_unavailable"] == nil {
		fields["normal_path_unavailable"] = nil
	}
	fields["expected_generation"] = *r.expected
	n, err := u.publisher.Incident(ctx, call, fields, m, u.now())
	if err != nil {
		if errors.Is(err, ErrBetaFence) {
			return nil, &apix.Error{Status: 503, Reason: ReasonStoreUnavailable, Detail: "Beta cache unavailable. Retry the same request."}
		}
		if errors.Is(err, ErrBetaPublish) {
			return nil, &apix.Error{Status: 503, Reason: ReasonStoreUnavailable, Detail: "Beta pointer committed. Retry the same request to refresh the feed."}
		}
		return nil, registryError(err)
	}
	return object{"operation": fields["operation"], "release_id": target, "generation": n}, nil
}

// ErrBetaFence means a rollback could not mark the cache before committing.
var ErrBetaFence = errors.New("beta cache unavailable")

// ErrBetaPublish means Firestore committed but the new projection is still pending.
var ErrBetaPublish = errors.New("beta publish unavailable")
