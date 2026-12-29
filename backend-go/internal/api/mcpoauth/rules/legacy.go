// Package rules defines how legacy MCP keys inherit scopes.
package rules

import (
	"slices"
	"time"
)

// EffectiveKeyScopes projects an API key for both authentication and metadata.
// Reject malformed presets before dropping unknown scopes. A missing creation
// time cannot establish eligibility for the old connector preset.
func EffectiveKeyScopes(raw any, explicit bool, created time.Time) []string {
	scopes := []string{}
	if !explicit {
		scopes = DefaultScopes()
	}
	allowed := SupportedScopes()
	eligible := explicit && !created.IsZero() && created.Before(time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC))
	add := func(scope string) {
		if !slices.Contains(allowed, scope) {
			eligible = false
		} else if !slices.Contains(scopes, scope) {
			scopes = append(scopes, scope)
		}
	}
	switch values := raw.(type) {
	case []any:
		for _, item := range values {
			if scope, ok := item.(string); ok {
				add(scope)
			} else {
				eligible = false
			}
		}
	case []string:
		for _, scope := range values {
			add(scope)
		}
	}
	slices.Sort(scopes)
	if eligible && slices.Equal(scopes, []string{"action_items.read", "conversations.read", "goals.read", "memories.read"}) {
		scopes = ReadOnlyScopes()
		slices.Sort(scopes)
	}
	return scopes
}
