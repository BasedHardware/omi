package rules

import "slices"

// IsBYOKFailure reports whether a failure is the caller's own key failing. Such a failure
// is always shown to the caller and is never answered from another provider or route.
func IsBYOKFailure(class FailureClass) bool {
	switch class {
	case BYOKAuth, BYOKQuota, BYOKRateLimit, BYOKUnsupportedProvider, MissingBYOKKey:
		return true
	case TimeoutBeforeOutput, Provider402OmiPaid, Provider429OmiPaid, ReservedCapacityUnavailable,
		Provider5xxOmiPaid, ProviderInvalidRequest, CapabilityMismatch, InvalidConfig:
		return false
	}
	return false
}

// neverCrossRoute reports whether a failure may never be answered by another route,
// whatever a route artifact says. These describe the request, the configuration or the
// caller's key, so another route would fail the same way or hide the cause.
func neverCrossRoute(class FailureClass) bool {
	switch class {
	case CapabilityMismatch, ProviderInvalidRequest, InvalidConfig,
		BYOKAuth, BYOKQuota, BYOKRateLimit, BYOKUnsupportedProvider, MissingBYOKKey:
		return true
	case TimeoutBeforeOutput, Provider402OmiPaid, Provider429OmiPaid, ReservedCapacityUnavailable, Provider5xxOmiPaid:
		return false
	}
	return true
}

// Retryable reports whether the same provider may be asked again after this failure.
func Retryable(class FailureClass) bool {
	switch class {
	case TimeoutBeforeOutput, Provider429OmiPaid, Provider5xxOmiPaid:
		return true
	case Provider402OmiPaid, ReservedCapacityUnavailable, ProviderInvalidRequest, BYOKAuth, BYOKQuota,
		BYOKRateLimit, BYOKUnsupportedProvider, MissingBYOKKey, CapabilityMismatch, InvalidConfig:
		return false
	}
	return false
}

// LKGEligible reports whether a failure on this route may be answered by another route
// (the last-known-good one) or, within the route, by its next provider. The route must
// list the failure in fallback_on and must not list it in never_fallback_on; Dream never
// falls back.
func LKGEligible(lane Lane, route Route, class FailureClass) bool {
	if lane.Traits.Dream || neverCrossRoute(class) {
		return false
	}
	if slices.Contains(route.Fallback.NeverFallbackOn, class) {
		return false
	}
	return slices.Contains(route.Fallback.FallbackOn, class)
}

// SelectLKG returns the last-known-good route when it may answer a failure of the active
// route. There is nothing to select when both pointers name the same artifact.
func SelectLKG(r Resolved, class FailureClass) (Route, bool) {
	if r.Active.ID != r.LastKnownGood.ID && LKGEligible(r.Lane, r.Active, class) {
		return r.LastKnownGood, true
	}
	return Route{}, false
}

// CanTryNextProvider reports whether the route's next provider may be tried after failed
// failed with class. A provider-rejected request is retried elsewhere in exactly one case:
// an Omi-paid, reserved-capacity Gemini primary whose only fallback is Luna, on a route and
// credential policy that both allow it. Every other failure follows the route's own
// fallback lists.
func CanTryNextProvider(pt PTPolicy, lane Lane, route Route, failed ProviderRef, class FailureClass) bool {
	if class != ProviderInvalidRequest {
		return LKGEligible(lane, route, class)
	}
	return route.Credential.Mode == OmiPaid &&
		failed == route.Primary &&
		failed.Provider == gemini &&
		route.ReservedCapacityOnly &&
		len(route.Fallbacks) == 1 && route.Fallbacks[0] == pt.LunaFallback &&
		slices.Contains(route.Fallback.FallbackOn, ProviderInvalidRequest) &&
		!slices.Contains(route.Fallback.NeverFallbackOn, ProviderInvalidRequest) &&
		slices.Contains(route.Credential.FallbackEligible, ProviderInvalidRequest) &&
		!slices.Contains(route.Credential.NeverFallback, ProviderInvalidRequest)
}

// Step is what the caller does after a provider attempt failed.
type Step uint8

// The steps after a failed attempt.
const (
	// StepFail returns the failure to the caller.
	StepFail Step = iota + 1
	// StepNextProvider tries the route's next provider.
	StepNextProvider
	// StepLKG tries the last-known-good route.
	StepLKG
)

// Attempt describes a failed provider attempt for NextStep.
type Attempt struct {
	Phase Phase
	Class FailureClass
	// Failed is the provider that failed; Last is true when it was the route's last one.
	Failed ProviderRef
	Last   bool
	// Capped is true when the request has a provider-attempt cap (live title, Dream,
	// single-dispatch Flex, a budgeted proactivity attempt): such a request never moves on.
	Capped bool
	// Streaming requests move to the next provider but never to another route.
	Streaming bool
	// OnLKG is true when the failed route is already the last-known-good one.
	OnLKG bool
}

// NextStep decides what follows a failed provider attempt. Once any output has reached the
// caller the answer is always StepFail: a second provider would send a second, different
// answer.
func NextStep(pt PTPolicy, r Resolved, route Route, a Attempt) Step {
	switch a.Phase {
	case AfterOutput:
		return StepFail
	case BeforeOutput:
	}
	if a.Capped {
		return StepFail
	}
	if !a.Last && !r.Lane.Traits.Dream && CanTryNextProvider(pt, r.Lane, route, a.Failed, a.Class) {
		return StepNextProvider
	}
	if a.Streaming || a.OnLKG {
		return StepFail
	}
	if _, ok := SelectLKG(r, a.Class); ok && route.ID == r.Active.ID {
		return StepLKG
	}
	return StepFail
}

// MaxAttempts is how many times one provider may be asked within a route: the route's
// retry limit, one on a Dream lane, and never more than what an attempt cap leaves.
// attemptsMade counts attempts already recorded for the request; attemptCap is zero when
// the request has none. Zero means the budget is spent and no attempt may be made.
func MaxAttempts(lane Lane, route Route, attemptCap, attemptsMade int) int {
	limit := max(route.MaxAttempts, 1)
	if lane.Traits.Dream {
		limit = 1
	}
	if attemptCap > 0 {
		limit = min(limit, attemptCap-attemptsMade)
	}
	return max(limit, 0)
}

// AttemptCap is the request's provider-attempt cap, or zero when it has none.
func AttemptCap(lane Lane, singleDispatchFlex, budgetedAttempt bool, callerCap int) int {
	if singleDispatchFlex || budgetedAttempt || lane.Traits.SingleAttempt || lane.Traits.Dream {
		return 1
	}
	return max(callerCap, 0)
}

// ActualFallback reports whether a success after earlier failures counts as a fallback.
// Across routes it always does. Within a route it does only when the provider or model that
// succeeded differs from every one that failed: asking the same provider and model again is
// a retry.
func ActualFallback(crossRoute bool, failed []ProviderRef, succeeded ProviderRef) bool {
	if len(failed) == 0 && !crossRoute {
		return false
	}
	if crossRoute {
		return true
	}
	return slices.ContainsFunc(failed, func(ref ProviderRef) bool { return ref != succeeded })
}

// MapProviderFailure turns a provider failure into the rejection the caller sees. The
// message never carries provider text.
func MapProviderFailure(class FailureClass, mode CredentialMode) *Rejection {
	message := "provider request failed: " + string(class)
	switch {
	case class == InvalidConfig:
		return invalidRouteConfig(message, "provider")
	case class == CapabilityMismatch:
		return capabilityMismatch(message, "provider")
	case class == ProviderInvalidRequest:
		return &Rejection{Code: CodeProviderRequestRejected, FailureClass: class, Param: "provider", Message: message}
	case mode == BYOK || IsBYOKFailure(class):
		return &Rejection{Code: CodeCredentialFailure, FailureClass: class, Param: "provider", Message: message}
	}
	return &Rejection{Code: CodeProviderFailure, FailureClass: class, Param: "provider", Message: message}
}

// UnsupportedProvider is the rejection for a route that names a provider the gateway has
// no adapter for.
func UnsupportedProvider(provider string, mode CredentialMode) *Rejection {
	if mode == BYOK {
		return &Rejection{
			Code: CodeCredentialFailure, FailureClass: BYOKUnsupportedProvider, Param: "provider",
			Message: "BYOK provider is not supported for this route: " + provider,
		}
	}
	return invalidRouteConfig("provider is not supported for this route: "+provider, "")
}

// MissingBYOKKeyRejection is the rejection for a BYOK request with no key for the provider.
func MissingBYOKKeyRejection(provider string) *Rejection {
	return &Rejection{
		Code: CodeCredentialFailure, FailureClass: MissingBYOKKey, Param: "credentials",
		Message: "BYOK key is required for provider " + provider,
	}
}
