package rules_test

import (
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Reproduces enforce_account_deletion_http_access, backend/utils/other/endpoints.py:121-134.
func TestGateMatchesPythonForEveryRecordedMarker(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, tc := range v.Gate.Markers {
		t.Run(fmt.Sprintf("exists=%v status=%#v", tc.Marker.Exists, tc.Marker.Raw), func(t *testing.T) {
			t.Parallel()
			decision := rules.Gate(tc.Marker.Exists, tc.Marker.Raw)
			if tc.Python.Status == 0 {
				if decision.Blocked {
					t.Fatalf("Go blocks a marker Python allows: %+v", decision)
				}
				return
			}
			if !decision.Blocked {
				t.Fatal("Go allows a marker Python blocks")
			}
			response := rules.GateRefused(decision)
			if response.Status != tc.Python.Status || response.Reason != rules.ReasonAccountDeleting {
				t.Fatalf("status %d reason %s, want %d", response.Status, response.Reason, tc.Python.Status)
			}
			if !sameJSON(t, response.Body(), map[string]any{"detail": tc.Python.Detail}) {
				t.Fatal("the 403 body differs from Python's")
			}
		})
	}
}

// Reproduces _account_deletion_status, backend/utils/other/endpoints.py:103-118.
func TestGateUnavailableIsPythons503(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	response := rules.GateUnavailable()
	if response.Status != v.Gate.Unreadable.Status || response.Reason != rules.ReasonGateUnavailable {
		t.Fatalf("status %d reason %s", response.Status, response.Reason)
	}
	if !sameJSON(t, response.Body(), map[string]any{"detail": v.Gate.Unreadable.Detail}) {
		t.Fatal("the 503 body differs from Python's")
	}
}

func TestGateRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name    string
		exists  bool
		raw     any
		blocked bool
		code    string
		status  string
	}{
		{"no marker allows", false, nil, false, "", ""},
		{"no marker allows even when a status value is passed", false, "in_progress", false, "", ""},
		{"a cancelled deletion allows", true, "cancelled", false, "", ""},
		{"a deletion stopped by billing allows", true, "billing_failed", false, "", ""},
		{"the grace state blocks with its own code", true, "pending_deletion", true, "account_pending_deletion", "pending_deletion"},
		{"a finished wipe still blocks", true, "completed", true, "account_deletion_in_progress", "completed"},
		{"an unknown status blocks", true, "something_new", true, "account_deletion_in_progress", "something_new"},
		{"the allow list is case sensitive", true, "CANCELLED", true, "account_deletion_in_progress", "CANCELLED"},
		{"a marker with no status blocks as invalid", true, nil, true, "account_deletion_in_progress", "__invalid_account_deletion_status__"},
		{"a marker with a non-string status blocks as invalid", true, 3.5, true, "account_deletion_in_progress", "__invalid_account_deletion_status__"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.Gate(tc.exists, tc.raw)
			if got.Blocked != tc.blocked || got.Code != tc.code || got.Status != tc.status {
				t.Fatalf("got %+v", got)
			}
		})
	}
}
