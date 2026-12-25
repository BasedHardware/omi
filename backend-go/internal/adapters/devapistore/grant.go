package devapistore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MemoryGrant checks the server-owned default memory grant for the calling key.
func (s *Store) MemoryGrant(ctx context.Context, call apix.Call) (string, error) {
	id := developer.KeyID(call.Principal())
	if id == "" {
		return "missing_app_or_key_identity", nil
	}
	state, err := s.point(ctx, call, "memory_control", "app_key_memory_grants")
	if err != nil {
		return "", err
	}
	grants := objectField(state, "grants")
	if grants == nil {
		return "malformed_app_key_scope_grant", nil
	}
	consumer := objectField(grants, appID)
	if consumer == nil {
		return "missing_app_key_scope_grant", nil
	}
	apps := objectField(consumer, "apps")
	if apps == nil {
		return "malformed_app_key_scope_grant", nil
	}
	app := objectField(apps, appID)
	if app == nil {
		return "missing_app_key_scope_grant", nil
	}
	keys := objectField(app, "keys")
	if keys == nil {
		return "malformed_app_key_scope_grant", nil
	}
	if keys[id] == nil {
		return "missing_app_key_scope_grant", nil
	}
	return memoryGrantReason(objectField(keys, id)), nil
}

func memoryGrantReason(grant developer.Document) string {
	enabled, boolOK := grant["enabled"].(bool)
	scopes, listOK := grant["scopes"].([]any)
	if !boolOK || !listOK {
		return "malformed_app_key_scope_grant"
	}
	read := false
	for _, item := range scopes {
		scope, ok := item.(string)
		if !ok || scope == "" {
			return "malformed_app_key_scope_grant"
		}
		read = read || scope == "memories.read"
	}
	switch {
	case !enabled:
		return "app_key_scope_grant_disabled"
	case !read:
		return "missing_persisted_scope_memories.read"
	}
	defaultRead, ok := grant["default_read"].(bool)
	switch {
	case !ok:
		return "malformed_app_key_scope_grant"
	case !defaultRead:
		return "missing_default_read_grant"
	default:
		return ""
	}
}
