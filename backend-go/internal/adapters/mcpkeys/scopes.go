package mcpkeys

import (
	"slices"
	"time"

	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
)

func defaultScopes() []string {
	scopes := mcpscopes.DefaultScopes()
	slices.Sort(scopes)
	return scopes
}

func scopeList(value any) ([]any, bool) {
	switch list := value.(type) {
	case []any:
		return list, true
	case []string:
		items := make([]any, len(list))
		for i, scope := range list {
			items[i] = scope
		}
		return items, true
	default:
		return nil, false
	}
}

func supported(scope string) bool {
	return slices.Contains(mcpscopes.SupportedScopes(), scope)
}

func normalizeScopes(raw any, explicit bool) []string {
	scopes := make([]string, 0)
	if !explicit {
		scopes = defaultScopes()
	}
	items, _ := scopeList(raw)
	for _, item := range items {
		scope, ok := item.(string)
		if ok && supported(scope) && !slices.Contains(scopes, scope) {
			scopes = append(scopes, scope)
		}
	}
	slices.Sort(scopes)
	return scopes
}

func effectiveScopes(doc map[string]any) []string {
	raw := doc["scopes"]
	explicit := doc["explicit_scopes"] == true
	scopes := normalizeScopes(raw, explicit)
	created, _ := doc["created_at"].(time.Time)
	if explicit && !scopeRepair(raw, scopes) {
		return mcpscopes.UpgradeLegacyReadScopes(scopes, created)
	}
	return scopes
}

func scopeRepair(raw any, normalized []string) bool {
	items, ok := scopeList(raw)
	if !ok {
		return true
	}
	seen := make(map[string]bool, len(items))
	for _, item := range items {
		scope, ok := item.(string)
		if !ok || !slices.Contains(normalized, scope) {
			return true
		}
		seen[scope] = true
	}
	return len(seen) != len(normalized)
}

func currentGrant(raw map[string]any, app, id string, scopes []string) bool {
	var grant any = raw
	for _, field := range []string{"grants", "mcp", "apps", app, "keys", id} {
		node, ok := grant.(map[string]any)
		if !ok {
			grant = nil
			break
		}
		grant = node[field]
	}
	read, write := slices.Contains(scopes, "memories.read"), slices.Contains(scopes, "memories.write")
	if !read && !write && !rules.Truthy(grant) {
		return true
	}
	node, ok := grant.(map[string]any)
	if !ok {
		return false
	}
	expected := make([]string, 0, 2)
	if read {
		expected = append(expected, "memories.read")
	}
	if write {
		expected = append(expected, "memories.write")
	}
	return node["enabled"] == true && node["default_read"] == read && node["archive_read"] == false &&
		node["write"] == write && !scopeRepair(node["scopes"], expected)
}
