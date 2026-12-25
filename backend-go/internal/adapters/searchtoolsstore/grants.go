package searchtoolsstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/searchtools"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func gateReason(f fields) string {
	if f == nil {
		return "missing_global_read_gate"
	}
	enabled, ok := f["memory_reads_enabled"].(bool)
	kill, valid := f["kill_switch_active"].(bool)
	if !ok || !valid {
		return "malformed_global_read_gate"
	}
	if kill {
		return "global_memory_read_kill_switch_active"
	}
	if !enabled {
		return "global_memory_reads_disabled"
	}
	return ""
}

func grants(state fields) (bool, bool, string) {
	v, exists := state["grants"]
	if !exists {
		return true, false, ""
	}
	raw, ok := v.(fields)
	if !ok {
		return false, false, "malformed_grants"
	}
	val, exists := raw["omi_chat"]
	if !exists {
		return true, false, ""
	}
	chat, ok := val.(fields)
	if !ok {
		return false, false, "malformed_consumer_grant"
	}
	enabled, ok := chat["default_memory"].(bool)
	if !ok {
		return false, false, "malformed_default_memory_grant"
	}
	archive, ok := chat["archive"].(bool)
	if _, exists = chat["archive"]; exists && !ok {
		return false, false, "malformed_archive_capability"
	}
	if !enabled {
		return false, false, "missing_chat_default_memory_grant"
	}
	return true, archive, ""
}

func normalize(uid string, state fields, s searchtools.Surface) searchtools.Grant {
	enabled, archive, reason := grants(state)
	requested := s == searchtools.Archive
	generation, valid := state["account_generation"].(int64)
	if _, ok := state["account_generation"]; ok && (!valid || generation < 0) {
		reason = "malformed_account_generation"
	}
	if id, ok := state["uid"]; ok && id != uid {
		reason = "uid_mismatch"
	}
	if schema, ok := state["schema_version"]; ok && schema != int64(1) {
		reason = "unsupported_memory_control_schema"
	}
	if requested && !archive && reason == "" {
		reason = "missing_chat_archive_capability"
	}
	allowed := reason == ""
	var fallback any
	decision := "USE_MEMORY"
	if allowed {
		reason = "ok"
	} else {
		fallback = reason
		decision = "DENY_MEMORY"
	}
	canArchive := requested && archive && allowed
	rollout := fields{
		"consumer": "omi_chat", "surface": s, "enabled": enabled, "reason": reason, "read_decision": decision, "mode": "read",
		"memory_reads_enabled": true, "legacy_reads_authoritative": false, "default_memory_grant": enabled, "archive_default_visible": false,
		"archive_capability": canArchive, "archive_capability_required": requested, "archive_capability_granted": canArchive,
		"explicit_archive_request": requested, "fallback_reason": fallback, "app_context": fields{"app_id": nil, "key_id": nil, "scopes": []string{}},
		"capabilities": fields{"legacy_only": false, "shadow_artifacts_enabled": false, "memory_writes_enabled": true, "memory_reads_enabled": true, "legacy_reads_authoritative": false},
	}
	return searchtools.Grant{Allowed: allowed, Archive: canArchive, Commit: strings.TrimSpace(str(state["vector_projection_commit_id"])), Generation: generation, Repair: state["vector_repair_outbox_enabled"] == true, Rollout: rollout}
}

// Authorize checks the global kill switch before reading any per-user memory state.
func (s Store) Authorize(ctx context.Context, c apix.Call, surface searchtools.Surface) (searchtools.Grant, error) {
	if err := c.Err(); err != nil {
		return searchtools.Grant{}, err
	}
	var gate fields
	if s.GlobalGate != nil {
		var err error
		gate, err = s.GlobalGate(ctx, c)
		if err != nil {
			return searchtools.Grant{}, err
		}
	}
	const source = "memory_control/global_read_gate"
	if reason := gateReason(gate); reason != "" {
		return searchtools.Grant{Rollout: fields{"source_path": source, "surface": surface, "consumer": "omi_chat", "read_decision": "DENY_MEMORY", "reason": reason, "fallback_reason": reason, "archive_default_visible": false}}, nil
	}
	var state fields
	control, err := docstore.Doc("users", c.Tenant(), "memory_control", "state")
	if err != nil {
		return searchtools.Grant{}, err
	}
	err = s.Docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error { _, e := tx.Get(control, &state); return e })
	if err != nil {
		return searchtools.Grant{}, err
	}
	grant := normalize(c.Tenant(), state, surface)
	grant.Gate = fields{"source_path": source, "read_decision": "USE_MEMORY", "reason": "ok", "fallback_reason": nil}
	return grant, nil
}
