package rules

import "strings"

// invalidStatus is what Python reports for a marker that exists but has no usable status
// (ACCOUNT_DELETION_INVALID_STATUS, backend/database/account_deletion_policy.py:12).
const invalidStatus = "__invalid_account_deletion_status__"

// graceStatus is the restorable grace state (ACCOUNT_DELETION_GRACE_STATUS, :17).
const graceStatus = "pending_deletion"

// GateDecision is what the account-deletion gate decided for one marker.
type GateDecision struct {
	// Blocked is true when the marker forbids access.
	Blocked bool
	// Code and Status are the fields of Python's 403 detail; empty when not blocked.
	Code, Status string
}

// Gate decides from a marker as read. It is the Go twin of
// enforce_account_deletion_http_access (backend/utils/other/endpoints.py:121-134) over
// normalize_account_deletion_status and account_deletion_blocks_access
// (backend/database/account_deletion_policy.py:78-89): no marker allows; a marker forbids
// unless its status is "cancelled" or "billing_failed"; a marker with a missing, empty or
// non-string status forbids and is reported with the invalid-status name.
func Gate(exists bool, raw any) GateDecision {
	if !exists {
		return GateDecision{}
	}
	status := invalidStatus
	if text, ok := raw.(string); ok && strings.TrimSpace(text) != "" {
		status = strings.TrimSpace(text)
	}
	switch status {
	case "cancelled", "billing_failed":
		return GateDecision{}
	case graceStatus:
		return GateDecision{Blocked: true, Code: "account_pending_deletion", Status: status}
	default:
		return GateDecision{Blocked: true, Code: "account_deletion_in_progress", Status: status}
	}
}
