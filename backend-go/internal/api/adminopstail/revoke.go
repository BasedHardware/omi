package adminopstail

import (
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (q *request) decodeCredit(body []byte) *apix.Error {
	var fields Object
	if len(body) == 0 || string(body) == "null" {
		return apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	if json.Unmarshal(body, &fields) != nil {
		return invalid()
	}
	var issues []apix.Issue
	if v, exists := fields["apply"]; exists {
		value, bad := bodyBool(v)
		q.Apply = value
		issues = append(issues, bad...)
	}
	if fields["approval_id"] != nil {
		approval, bad := bodyString(fields, "approval_id")
		q.Approval = strings.TrimSpace(approval)
		issues = append(issues, bad...)
	}
	allowed := []string{"apply", "approval_id"}
	if q.name == "grant" {
		allowed = append(allowed, "hours", "seconds", "namespace", "allow_partial", "expires_days")
		issues = append(issues, q.credit.decodeGrant(fields)...)
	} else {
		allowed = append(allowed, "grant_id")
		key, bad := bodyString(fields, "grant_id")
		q.credit.GrantID = key
		issues = append(issues, bad...)
	}
	for _, name := range slices.Sorted(maps.Keys(fields)) {
		if !slices.Contains(allowed, name) {
			issues = append(issues, apix.Issue{Type: "extra_forbidden", Loc: []any{"body", name}, Msg: "Extra inputs are not permitted", Input: fields[name]})
		}
	}
	if len(issues) > 0 {
		return apix.Invalid(issues...)
	}
	if q.Apply && q.Approval == "" {
		return fault(422, "approval_id is required when apply is true")
	}
	if q.name == "grant" && (q.credit.Hours == nil) == (q.credit.Seconds == nil) {
		return fault(422, "pass exactly one of hours or seconds")
	}
	return nil
}

func bodyString(fields Object, name string) (string, []apix.Issue) {
	value, found := fields[name]
	text, ok := value.(string)
	e := apix.Issue{Loc: []any{"body", name}, Input: value}
	switch {
	case !found:
		e.Type, e.Msg, e.Input = "missing", "Field required", fields
	case !ok:
		e.Type, e.Msg = "string_type", "Input should be a valid string"
	case name == "grant_id" && text == "":
		e.Type, e.Msg, e.Context = "string_too_short", "String should have at least 1 character", Object{"min_length": 1}
	case utf8.RuneCountInString(text) > 200:
		e.Type, e.Msg, e.Context = "string_too_long", "String should have at most 200 characters", Object{"max_length": 200}
	default:
		return text, nil
	}
	return "", []apix.Issue{e}
}

func bodyBool(raw any) (bool, []apix.Issue) {
	switch strings.ToLower(fmt.Sprint(raw)) {
	case "true", "yes", "t", "y", "on", "1":
		return true, nil
	case "false", "no", "f", "n", "off", "0":
		return false, nil
	}
	e := apix.Issue{Loc: []any{"body", "apply"}, Input: raw, Type: "bool_type", Msg: "Input should be a valid boolean"}
	switch raw.(type) {
	case string, float64:
		e.Type = "bool_parsing"
		e.Msg += ", unable to interpret input"
	}
	return false, []apix.Issue{e}
}
