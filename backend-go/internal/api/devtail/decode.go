package devtail

import (
	"encoding/json"
	"errors"
	"regexp"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type keyRequest struct {
	name     string
	scopes   []string
	explicit bool
}

func decode(body []byte, allowed, defaults []string, mcp bool) (keyRequest, *apix.Error) {
	var raw any
	if len(body) > 0 {
		if err := json.Unmarshal(body, &raw); err != nil {
			if syntax, ok := errors.AsType[*json.SyntaxError](err); ok {
				return keyRequest{}, apix.BadJSON(max(0, syntax.Offset-1))
			}
			return keyRequest{}, apix.BadJSON(0)
		}
	}
	if raw == nil {
		return keyRequest{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	fields, ok := raw.(map[string]any)
	if !ok {
		return keyRequest{}, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: raw})
	}
	name, items, issues := validate(fields)
	if len(issues) > 0 {
		return keyRequest{}, apix.Invalid(issues...)
	}
	key := keyRequest{name: strings.TrimSpace(name), scopes: defaults, explicit: fields["scopes"] != nil}
	if key.name == "" {
		return keyRequest{}, Refuse(422, "Key name cannot be empty")
	}
	if key.explicit {
		key.scopes = slices.DeleteFunc(slices.Clone(allowed), func(scope string) bool { return !slices.Contains(items, any(scope)) })
		if (mcp && len(items) == 0) || slices.ContainsFunc(items, func(item any) bool { scope, ok := item.(string); return !ok || !slices.Contains(allowed, scope) }) {
			return keyRequest{}, Refuse(400, "Invalid scopes. Available: ['"+strings.Join(allowed, "', '")+"']")
		}
	}
	if regexp.MustCompile("omi_(mcp|dev)_[0-9a-f]{32}").MatchString(key.name) {
		return keyRequest{}, Refuse(422, "API key name must not contain a raw API key")
	}
	if mcp {
		slices.Sort(key.scopes)
	}
	return key, nil
}

func validate(d map[string]any) (string, []any, []apix.Issue) {
	var name string
	var issues []apix.Issue
	if v, ok := d["name"]; !ok {
		issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", "name"}, Msg: "Field required", Input: d})
	} else if name, ok = v.(string); !ok {
		issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "name"}, Msg: "Input should be a valid string", Input: v})
	}
	if d["scopes"] == nil {
		return name, nil, issues
	}
	list, ok := d["scopes"].([]any)
	if !ok {
		return name, nil, append(issues, apix.Issue{Type: "list_type", Loc: []any{"body", "scopes"}, Msg: "Input should be a valid list", Input: d["scopes"]})
	}
	for i, v := range list {
		if _, ok := v.(string); !ok {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", "scopes", i}, Msg: "Input should be a valid string", Input: v})
		}
	}
	return name, list, issues
}
