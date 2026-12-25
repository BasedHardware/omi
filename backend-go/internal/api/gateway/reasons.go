package gateway

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The unit's reasons: why a request ended as it did. Service-auth refusals use the shell's.
const (
	ReasonNotReady         apix.Reason = "gateway_not_ready"
	ReasonInvalidRequest   apix.Reason = "gateway_invalid_request"
	ReasonModelNotFound    apix.Reason = "gateway_model_not_found"
	ReasonUnsupported      apix.Reason = "gateway_unsupported"
	ReasonRouteConfig      apix.Reason = "gateway_route_config"
	ReasonProviderAuth     apix.Reason = "gateway_credential"
	ReasonBYOKThrottled    apix.Reason = "gateway_byok_throttled"
	ReasonProviderRejected apix.Reason = "gateway_provider_rejected"
	ReasonProviderFailed   apix.Reason = "gateway_provider_failed"
	ReasonKeyedReplay      apix.Reason = "gateway_keyed_replay"
	ReasonKeyedRefused     apix.Reason = "gateway_keyed_refused"
	ReasonKeyedConflict    apix.Reason = "gateway_keyed_conflict"
	ReasonKeyedPending     apix.Reason = "gateway_keyed_pending"
	// ReasonKeyedStalled is a key whose outcome is unknown: held, never re-dispatched.
	ReasonKeyedStalled      apix.Reason = "gateway_keyed_stalled"
	ReasonKeyedExpired      apix.Reason = "gateway_keyed_expired"
	ReasonKeyedOwnerDeleted apix.Reason = "gateway_keyed_owner_deleting"
	ReasonKeyedNotFound     apix.Reason = "gateway_keyed_not_found"
	ReasonKeyedStore        apix.Reason = "gateway_keyed_store_unavailable"
	ReasonStreamUnsupported apix.Reason = "gateway_stream_not_ported"
)

// Reasons lists every reason this unit can emit.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonNotReady, ReasonInvalidRequest, ReasonModelNotFound, ReasonUnsupported, ReasonRouteConfig,
		ReasonProviderAuth, ReasonBYOKThrottled, ReasonProviderRejected, ReasonProviderFailed, ReasonKeyedReplay,
		ReasonKeyedRefused, ReasonKeyedConflict, ReasonKeyedPending, ReasonKeyedStalled, ReasonKeyedExpired,
		ReasonKeyedOwnerDeleted, ReasonKeyedNotFound, ReasonKeyedStore, ReasonStreamUnsupported,
	}
}

// failureReason is the reason of a gateway error body.
func failureReason(f rules.Failure) apix.Reason {
	if f.Class == rules.BYOKRateLimit || f.Class == rules.BYOKQuota {
		return ReasonBYOKThrottled
	}
	switch f.Code {
	case rules.CodeInvalidRequest:
		return ReasonInvalidRequest
	case rules.CodeModelNotFound:
		return ReasonModelNotFound
	case rules.CodeUnsupportedModel, rules.CodeCapabilityNotSupported:
		return ReasonUnsupported
	case rules.CodeInvalidRouteConfig:
		return ReasonRouteConfig
	case rules.CodeProviderAuthFailure:
		return ReasonProviderAuth
	case rules.CodeProviderRequestRejected:
		return ReasonProviderRejected
	case rules.CodeProviderFailure:
		return ReasonProviderFailed
	}
	return apix.ReasonUnknown
}

// keyedReason is the reason of a keyed-protocol outcome.
func keyedReason(code rules.ProtocolCode) apix.Reason {
	switch code {
	case rules.KeyedOK:
		return apix.ReasonOK
	case rules.KeyedConflict:
		return ReasonKeyedConflict
	case rules.KeyedPending:
		return ReasonKeyedPending
	case rules.KeyedIndeterminate:
		return ReasonKeyedStalled
	case rules.KeyedExpired:
		return ReasonKeyedExpired
	case rules.KeyedOwnerUnavailable:
		return ReasonKeyedOwnerDeleted
	case rules.KeyedNotFound, rules.KeyedNoCompletion:
		return ReasonKeyedNotFound
	case rules.KeyedDisabled, rules.KeyedEnvironment, rules.KeyedStoreBusy, rules.KeyedStoreUnavailable:
		return ReasonKeyedStore
	case rules.KeyedInvalidKey, rules.KeyedOwnerRequired, rules.KeyedProactivity, rules.KeyedTooLarge,
		rules.KeyedInvalidBody, rules.KeyedNonStreamingObject, rules.KeyedOperationsRoute,
		rules.KeyedManagedNotesRequired:
		return ReasonKeyedRefused
	}
	return apix.ReasonUnknown
}
