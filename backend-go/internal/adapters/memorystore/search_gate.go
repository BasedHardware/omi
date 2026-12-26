package memorystore

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func globalReason(f fields, exists bool, err error) string {
	enabled, ok := f["memory_reads_enabled"].(bool)
	kill, valid := f["kill_switch_active"].(bool)
	switch {
	case err != nil:
		return "global_read_gate_read_failed"
	case !exists:
		return "missing_global_read_gate"
	case !ok || !valid:
		return "malformed_global_read_gate"
	case kill:
		return "global_memory_read_kill_switch_active"
	case !enabled:
		return "global_memory_reads_disabled"
	}
	return ""
}

func chatReason(uid string, f fields) string {
	if owner, set := f["uid"]; set && owner != uid {
		return "uid_mismatch"
	}
	if ver, set := f["schema_version"]; set && ver != int64(1) && ver != true && ver != float64(1) {
		return "unsupported_memory_control_schema"
	}
	const malformed = "malformed_memory_control_state"
	if v, set := f["account_generation"]; set {
		if n, ok := v.(int64); !ok || n < 0 {
			return malformed
		}
	}
	if _, set := f["grants"]; !set {
		return ""
	}
	grants := f.object("grants")
	if grants == nil {
		return malformed
	}
	if _, set := grants["omi_chat"]; !set {
		return ""
	}
	chat := grants.object("omi_chat")
	allowed, ok := chat["default_memory"].(bool)
	if !ok {
		return malformed
	}
	if val, set := chat["archive"]; set && !isBoolean(val) {
		return malformed
	}
	if !allowed {
		return "missing_chat_default_memory_grant"
	}
	return ""
}

func searchDecision(global bool, reason string) productRow {
	allowed := reason == ""
	d := productRow{"read_decision": "USE_MEMORY", "fallback_reason": nil, "reason": "ok"}
	if !allowed {
		d["read_decision"], d["reason"], d["fallback_reason"] = "DENY_MEMORY", reason, reason
	}
	if global {
		d["source_path"] = "memory_control/global_read_gate"
		if allowed {
			return d
		}
	} else {
		d["mode"], d["enabled"], d["default_memory_grant"] = "read", allowed, allowed
		d["memory_reads_enabled"], d["legacy_reads_authoritative"] = true, false
		d["archive_capability"], d["archive_capability_granted"] = false, false
		d["capabilities"] = productRow{"legacy_only": false, "shadow_artifacts_enabled": false, "memory_writes_enabled": true, "memory_reads_enabled": true, "legacy_reads_authoritative": false}
		if allowed {
			d["vector_repair_outbox_enabled"] = nil
		}
	}
	d["surface"], d["consumer"] = "product_default_search", "omi_chat"
	d["archive_default_visible"], d["archive_capability_required"], d["explicit_archive_request"] = false, false, false
	d["app_context"] = productRow{"app_id": nil, "key_id": nil, "scopes": []string{}}
	return d
}

func (s *Product) authorizeSearch(ctx context.Context, c apix.Call, remaining *int) error {
	uid := c.Tenant()
	gate, err := docstore.Doc("memory_control", "global_read_gate")
	if err != nil {
		return err
	}
	state, err := docstore.Doc("users", uid, "memory_control", "state")
	if err != nil {
		return err
	}
	return s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var config, control productRow
		exists, e := tx.Get(gate, &config)
		if reason := globalReason(config, exists, e); reason != "" {
			return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: searchDecision(true, reason)}
		}
		exists, e = tx.Get(state, &control)
		*remaining = s.MaxDocuments - 1
		if exists {
			*remaining--
		}
		if *remaining < 0 {
			return searchBusy()
		}
		reason := chatReason(uid, control)
		if e != nil {
			reason = "memory_control_read_failed"
		}
		if reason != "" {
			return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: searchDecision(false, reason)}
		}
		return nil
	})
}
