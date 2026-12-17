package pilot

import "strings"

// invalidDeletionStatus is what Python reports for a marker whose status is missing, empty
// or not a string (ACCOUNT_DELETION_INVALID_STATUS in database/account_deletion_policy.py).
const invalidDeletionStatus = "__invalid_account_deletion_status__"

type gateDetailWire struct {
	Code      string `json:"code"`
	Status    string `json:"status"`
	Retryable bool   `json:"retryable"`
}

// Gate decides whether an account's deletion marker blocks the request, and with what body
// (enforce_account_deletion_http_access in backend/utils/other/endpoints.py). No marker, or
// one whose status restores access, lets the request through and returns nil.
func Gate(exists bool, rawStatus any) *Reply {
	if !exists {
		return nil
	}
	status := invalidDeletionStatus
	if text, ok := rawStatus.(string); ok && strings.TrimSpace(text) != "" {
		status = strings.TrimSpace(text)
	}
	switch status {
	case "cancelled", "billing_failed":
		return nil
	}
	code := "account_deletion_in_progress"
	if status == "pending_deletion" {
		code = "account_pending_deletion"
	}
	return refuse(403, gateDetailWire{Code: code, Status: status, Retryable: false})
}
