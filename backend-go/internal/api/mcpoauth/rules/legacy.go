package rules

import (
	"slices"
	"time"
)

// UpgradeLegacyReadScopes applies only to validated, explicit API key scopes in sorted order.
// Missing or ambiguous creation times never establish eligibility.
func UpgradeLegacyReadScopes(scopes []string, created time.Time) []string {
	if !created.IsZero() && created.Before(time.Date(2026, 12, 14, 0, 0, 0, 0, time.UTC)) &&
		slices.Equal(scopes, []string{"action_items.read", "conversations.read", "goals.read", "memories.read"}) {
		scopes = ReadOnlyScopes()
		slices.Sort(scopes)
	}
	return scopes
}
