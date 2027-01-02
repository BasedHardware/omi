package workstreams

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

const reasonAttentionVisibility apix.Reason = "attention_visibility_unavailable"
const reasonFocusMissing apix.Reason = "focus_session_missing"

// ReasonEventVisibility indicates an incomplete evidence marker read.
const ReasonEventVisibility apix.Reason = "event_visibility_unavailable"

// Reasons lists the unit's closed set of response reasons.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonFocusMissing, reasonAttentionMissing, reasonAttentionVisibility, reasonWorkflowMissing, reasonWorkflowConflict, reasonBlankID, ReasonEventVisibility}
}
