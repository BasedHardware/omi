// Package rules contains the Developer API's pure authorization and projection rules.
package rules

import "slices"

// Scope names the scopes checked by read routes.
const (
	ConversationsRead = "conversations:read"
	MemoriesRead      = "memories:read"
	ActionItemsRead   = "action_items:read"
	GoalsRead         = "goals:read"
	PeopleRead        = "people:read"
	ProfileRead       = "profile:read"
	ScreenRead        = "screen_activity:read"
)

// ReadOnly returns the effective scopes of a legacy credential.
func ReadOnly() []string {
	return []string{ConversationsRead, MemoriesRead, ActionItemsRead, GoalsRead}
}

// HasScope checks a credential's effective grant.
func HasScope(scopes []string, required string) bool {
	if scopes == nil {
		scopes = ReadOnly()
	}
	return slices.Contains(scopes, required)
}

// Scopes decodes the stored grant and reports whether it contained only valid scope
// names. A null or missing value is the legacy grant. Every other non-list denies all.
func Scopes(value any) ([]string, bool) {
	if value == nil {
		return nil, true
	}
	return normalize(value, Available())
}

// Available lists Developer scopes in canonical storage order.
func Available() []string {
	return []string{
		ConversationsRead, "conversations:write", MemoriesRead, "memories:write",
		ActionItemsRead, "action_items:write", GoalsRead, "goals:write", PeopleRead, ProfileRead, ScreenRead,
	}
}

func normalize(value any, allowed []string) ([]string, bool) {
	out := make([]string, 0, len(allowed))
	items, list := value.([]any)
	if !list {
		return out, false
	}
	selected := make(map[string]bool, len(allowed))
	valid := true
	for _, item := range items {
		scope, ok := item.(string)
		if !ok || !slices.Contains(allowed, scope) {
			valid = false
			continue
		}
		selected[scope] = true
	}
	for _, scope := range allowed {
		if selected[scope] {
			out = append(out, scope)
		}
	}
	return out, valid
}
