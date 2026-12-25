package workstreams

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

const reasonFocusMissing apix.Reason = "focus_session_missing"

// Reasons lists the unit's closed set of response reasons.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonFocusMissing, reasonAttentionMissing, reasonWorkflowMissing, reasonWorkflowConflict, reasonBlankID}
}
