package updates

import (
	"context"
	"encoding/json"
	"regexp"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// FastAPI collects required header and body errors before the operator check.
func operator(ctx context.Context, admin *apix.AdminKey, path string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		var issues []apix.Issue
		if path != admissionPath && len(in.HeaderValues("Secret-Key")) == 0 {
			issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"header", "secret-key"}, Msg: "Field required"})
		}
		if _, err := controlBody(path, issues...)(in); err != nil {
			return apix.Principal{}, err
		}
		if admin == nil {
			return apix.Principal{}, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "You are not authorized to perform this action"}
		}
		header := in.Header
		in.Header = func(name string) string {
			if strings.EqualFold(name, "X-Admin-Key") {
				return ""
			}
			return header(name)
		}
		return admin.Authenticate(ctx, apix.AuthAdminKey, in)
	}
}

func (u control) promote(ctx context.Context, c apix.Call, r controlRequest) (object, error) {
	if r.fields["channel"] != "stable" {
		return nil, conflict("generic channel promotion is stable-only")
	}
	if r.fields["platform"] != "macos" {
		return nil, conflict(rules.RefusalTarget.Detail())
	}
	id, ok := r.fields["release_id"].(string)
	if !ok {
		return nil, conflict(rules.RefusalParameter.Detail())
	}
	change := rules.StableChange{ReleaseID: strings.TrimSpace(id), Expected: r.expected, Repoint: r.fields["operation"] == "repoint"}
	if change.ReleaseID == "" {
		return nil, conflict(rules.RefusalParameter.Detail())
	}
	if current, ok := r.fields["expected_current_release_id"].(string); ok {
		change.Current = &current
	}
	if change.Repoint && (change.Expected == nil || change.Current == nil) {
		return nil, conflict(rules.RefusalState.Detail())
	}
	if serving, valid := r.fields["serving_backends"].(object); valid {
		if !servingDefaults(serving) {
			return nil, conflict(rules.RefusalParameter.Detail())
		}
		change.Serving = serving
	}
	p, err := u.store.PromoteStable(ctx, c, change, u.now())
	if err != nil {
		return nil, registryError(err)
	}
	if err = u.publisher.InvalidateStable(ctx, c); err != nil {
		return nil, registryError(err)
	}
	p = pointerFields(p, "platform", "channel", "release_id", "version", "build_number", "generation", "updated_at", "serving_backends")
	if observed, ok := p["serving_backends"].(object); ok {
		serving := pointerFields(observed, "captured_at", "desktop_backend", "api_backend")
		if desktop, ok := serving["desktop_backend"].(object); ok {
			serving["desktop_backend"] = pointerFields(desktop, "release_sha", "release_channel", "chat_contract_version", "health_url")
		}
		if api, ok := serving["api_backend"].(object); ok {
			serving["api_backend"] = pointerFields(api, "release_sha", "health_url")
		}
		p["serving_backends"] = serving
	}
	if t, ok := p["updated_at"].(time.Time); ok {
		p["updated_at"] = rules.PyISOFormat(t)
	}
	return object{"success": true, "pointer": p}, nil
}

var (
	stablePlatform = regexp.MustCompile("^(macos|windows|linux)$")
	stableChannel  = regexp.MustCompile("^(beta|stable)$")
	servingSHA     = regexp.MustCompile("^[0-9a-f]{40}$")
)

func stringIssue(fields object, key string, required bool, pattern *regexp.Regexp) []apix.Issue {
	v, found := fields[key]
	if !required && v == nil {
		return nil
	}
	if !found {
		return []apix.Issue{missingPublisherField(fields, key)}
	}
	loc := []any{"body", key}
	s, ok := v.(string)
	if !ok {
		return []apix.Issue{{Type: "string_type", Loc: loc, Msg: "Input should be a valid string", Input: v}}
	}
	if pattern != nil && !pattern.MatchString(s) {
		return []apix.Issue{{Type: "string_pattern_mismatch", Loc: loc, Msg: "String should match pattern '" + pattern.String() + "'", Input: v, Context: object{"pattern": pattern.String()}}}
	}
	return nil
}

func (r *controlRequest) stable(body []byte) []apix.Issue {
	f := r.fields
	issues := stringIssue(f, "platform", true, stablePlatform)
	issues = append(issues, stringIssue(f, "channel", true, stableChannel)...)
	issues = append(issues, stringIssue(f, "release_id", true, nil)...)
	if f["expected_generation"] != nil {
		var issue *apix.Issue
		r.expected, issue = previewExpected(f["expected_generation"])
		if issue != nil {
			issues = append(issues, *issue)
		}
	}
	issues = append(issues, stringIssue(f, "expected_current_release_id", false, nil)...)
	if op, exists := f["operation"]; exists && op != "promote" && op != "repoint" {
		const choices = "'promote' or 'repoint'"
		issues = append(issues, apix.Issue{Type: "literal_error", Loc: []any{"body", "operation"}, Msg: "Input should be " + choices, Input: op, Context: object{"expected": choices}})
	}
	if f["serving_backends"] != nil {
		issues = append(issues, observation(f, "serving_backends", body)...)
	}
	return append(issues, extraFields(body, f, "platform", "channel", "release_id", "expected_generation", "expected_current_release_id", "operation", "serving_backends")...)
}

func observation(parent object, key string, body []byte) []apix.Issue {
	v, exists := parent[key]
	if !exists {
		return []apix.Issue{missingPublisherField(parent, key)}
	}
	fields, ok := v.(object)
	if !ok {
		return []apix.Issue{{Type: "model_attributes_type", Loc: []any{"body", key}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: v}}
	}
	var raw map[string]json.RawMessage
	if err := json.Unmarshal(body, &raw); err != nil {
		return nil
	}
	var issues []apix.Issue
	var keys []string
	if key == "serving_backends" {
		keys = []string{"desktop_backend", "api_backend", "captured_at"}
		for _, k := range keys[:2] {
			issues = append(issues, observation(fields, k, raw[key])...)
		}
		issues = append(issues, servingString(fields, "captured_at")...)
	} else {
		keys = []string{"release_sha", "health_url"}
		if key == "desktop_backend" {
			keys = []string{"release_sha", "release_channel", "chat_contract_version", "health_url"}
		}
		for _, k := range keys {
			issues = append(issues, servingString(fields, k)...)
		}
	}
	issues = append(issues, extraFields(raw[key], fields, keys...)...)
	for i := range issues {
		issues[i].Loc = append([]any{"body", key}, issues[i].Loc[1:]...)
	}
	return issues
}

func servingString(f object, k string) []apix.Issue {
	required := k == "health_url" || k == "captured_at"
	if issues := stringIssue(f, k, required, nil); len(issues) > 0 {
		return issues
	}
	if f[k] == nil {
		return nil
	}
	s, ok := f[k].(string)
	if !ok {
		return stringIssue(f, k, required, nil)
	}
	loc := []any{"body", k}
	if required && s == "" {
		return []apix.Issue{{Type: "string_too_short", Loc: loc, Msg: "String should have at least 1 character", Input: s, Context: object{"min_length": 1}}}
	}
	msg := ""
	if k == "release_sha" && !servingSHA.MatchString(s) {
		msg = "release_sha must be 40 lowercase hex or null"
	}
	if k == "captured_at" {
		t, err := time.Parse(time.RFC3339Nano, strings.Replace(s, " ", "T", 1))
		if err != nil {
			msg = "captured_at must be ISO-8601 UTC"
		} else {
			f[k] = rules.RFC3339Z(t)
		}
	}
	if msg != "" {
		return []apix.Issue{{Type: "value_error", Loc: loc, Msg: "Value error, " + msg, Input: s, Context: object{"error": object{}}}}
	}
	return nil
}

func servingDefaults(serving object) bool {
	// Apply model defaults only after validation so errors retain their original input.
	for _, backend := range []string{"api_backend", "desktop_backend"} {
		row, ok := serving[backend].(object)
		if !ok {
			return false
		}
		keys := []string{"release_sha"}
		if backend == "desktop_backend" {
			keys = append(keys, "release_channel", "chat_contract_version")
		}
		for _, k := range keys {
			if _, present := row[k]; !present {
				row[k] = nil
			}
		}
	}

	return true
}
