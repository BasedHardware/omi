package telemetry

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// The unit's reasons: why a request ended as it did, on the shell's request metric. None is
// on the wire. Authentication, the deletion gate, the shell's rate limit, FastAPI-shaped
// validation (invalid_request, bad_json) and deadlines are the shell's reasons.
const (
	// ReasonTelemetryInvalid is a client-telemetry body or query the frozen contract refuses.
	ReasonTelemetryInvalid apix.Reason = "telemetry_invalid"
	// ReasonTelemetryTooLarge is a batch body over 128 KiB.
	ReasonTelemetryTooLarge apix.Reason = "telemetry_too_large"
	// ReasonTelemetryConflict is an event id reused with another payload, or a seal refused
	// because the day was written to in the last 15 minutes.
	ReasonTelemetryConflict apix.Reason = "telemetry_conflict"
	// ReasonTelemetryRateLimited is the per-owner batch limit kept in the document store.
	ReasonTelemetryRateLimited apix.Reason = "telemetry_rate_limited"
	// ReasonTelemetryUnavailable is a store fault, or an aggregate document that is full.
	ReasonTelemetryUnavailable apix.Reason = "telemetry_unavailable"
	// ReasonTelemetryTruncated is an aggregates query over the row bound.
	ReasonTelemetryTruncated apix.Reason = "telemetry_truncated"
	// ReasonTelemetryOwnerRequired is an enrollment with a blank owner.
	ReasonTelemetryOwnerRequired apix.Reason = "telemetry_owner_required"
	// ReasonFleetRefused is a fleet beacon the registry, schema or window refuses.
	ReasonFleetRefused apix.Reason = "fleet_refused"
	// ReasonFleetTooLarge is a fleet beacon over 64 KiB.
	ReasonFleetTooLarge apix.Reason = "fleet_too_large"
	// ReasonFleetRateLimited is the twelve-per-hour fleet limit.
	ReasonFleetRateLimited apix.Reason = "fleet_rate_limited"
	// ReasonFleetLimiterUnavailable is the fleet limiter failing closed.
	ReasonFleetLimiterUnavailable apix.Reason = "fleet_limiter_unavailable"
	// ReasonFeedbackTargetMissing is feedback for a conversation or recording the caller
	// does not have.
	ReasonFeedbackTargetMissing apix.Reason = "feedback_target_missing"
	// ReasonFeedbackConflict is a feedback id reused for a different event.
	ReasonFeedbackConflict apix.Reason = "feedback_conflict"
	// ReasonFeedbackUnavailable is a store fault while reading or writing feedback.
	ReasonFeedbackUnavailable apix.Reason = "feedback_unavailable"
	// ReasonCSATInvalid is a rating the route's own checks refuse.
	ReasonCSATInvalid apix.Reason = "csat_invalid"
	// ReasonCSATUnavailable is a store fault while recording a rating.
	ReasonCSATUnavailable apix.Reason = "csat_unavailable"
	// ReasonUnsubscribeServed labels a served confirmation or completion page.
	ReasonUnsubscribeServed apix.Reason = "unsubscribe_served"
	// ReasonUnsubscribeInvalid is a missing, malformed or forged unsubscribe token.
	ReasonUnsubscribeInvalid apix.Reason = "unsubscribe_invalid"
	// ReasonUnsubscribeUnavailable is an opt-out that could not be written; the caller sees
	// the same neutral page as for a bad token.
	ReasonUnsubscribeUnavailable apix.Reason = "unsubscribe_unavailable"
	// ReasonAnnouncementInvalid is an announcements request the route's own checks refuse.
	ReasonAnnouncementInvalid apix.Reason = "announcement_invalid"
	// ReasonAnnouncementMissing is an announcement id that names no document.
	ReasonAnnouncementMissing apix.Reason = "announcement_missing"
	// ReasonAnnouncementExists is a create for an id that is taken.
	ReasonAnnouncementExists apix.Reason = "announcement_exists"
	// ReasonAnnouncementUnavailable is a store fault on a route that cannot serve an empty
	// list instead.
	ReasonAnnouncementUnavailable apix.Reason = "announcement_unavailable"
)

// Reasons lists every reason the unit can emit, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonTelemetryInvalid, ReasonTelemetryTooLarge, ReasonTelemetryConflict, ReasonTelemetryRateLimited,
		ReasonTelemetryUnavailable, ReasonTelemetryTruncated, ReasonTelemetryOwnerRequired, ReasonFleetRefused,
		ReasonFleetTooLarge, ReasonFleetRateLimited, ReasonFleetLimiterUnavailable, ReasonFeedbackTargetMissing,
		ReasonFeedbackConflict, ReasonFeedbackUnavailable, ReasonCSATInvalid, ReasonCSATUnavailable,
		ReasonUnsubscribeServed, ReasonUnsubscribeInvalid, ReasonUnsubscribeUnavailable, ReasonAnnouncementInvalid, ReasonAnnouncementMissing,
		ReasonAnnouncementExists, ReasonAnnouncementUnavailable,
	}
}
