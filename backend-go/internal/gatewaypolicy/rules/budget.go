package rules

import (
	"maps"
	"math"
	"strconv"
	"time"
)

// OutputBudgetSource says where a request's output cap came from.
type OutputBudgetSource string

// The output budget sources.
const (
	BudgetFromCaller OutputBudgetSource = "caller"
	BudgetFromRoute  OutputBudgetSource = "route_default"
	BudgetNone       OutputBudgetSource = "none"
)

// OutputBudget is the output cap that applies to a provider request.
type OutputBudget struct {
	Source OutputBudgetSource
	// MaxCompletionTokens is meaningful unless Source is BudgetNone.
	MaxCompletionTokens int64
}

// callerLimit is the caller's own cap: max_completion_tokens when it is an integer, else
// max_tokens when that is. A boolean is not an integer.
func callerLimit(request map[string]any) (int64, bool) {
	for _, name := range []string{"max_completion_tokens", "max_tokens"} {
		if limit, ok := asInt(request[name]); ok {
			return limit, true
		}
		// Python integers can exceed int64. Preserve the original cap on the
		// wire and saturate only the metric value in the highest bucket.
		if positiveInt(request[name]) {
			return math.MaxInt64, true
		}
	}
	return 0, false
}

// ApplyOutputBudget returns the provider request with the route's default output cap set,
// but only when the route has one and the caller supplied none. The caller's cap always wins.
// The input map is not modified.
func ApplyOutputBudget(request map[string]any, routeBudget int) (map[string]any, OutputBudget) {
	if limit, ok := callerLimit(request); ok {
		return request, OutputBudget{Source: BudgetFromCaller, MaxCompletionTokens: limit}
	}
	if routeBudget <= 0 {
		return request, OutputBudget{Source: BudgetNone}
	}
	capped := maps.Clone(request)
	if capped == nil {
		capped = map[string]any{}
	}
	capped["max_completion_tokens"] = json64(int64(routeBudget))
	return capped, OutputBudget{Source: BudgetFromRoute, MaxCompletionTokens: int64(routeBudget)}
}

func bucket(value int64, bounds []int64, over string) string {
	for _, bound := range bounds {
		if value <= bound {
			return "le_" + strconv.FormatInt(bound, 10)
		}
	}
	return over
}

// OutputBudgetBucket is the bounded metric label for an output cap.
func OutputBudgetBucket(b OutputBudget) string {
	if b.Source == BudgetNone {
		return "none"
	}
	return bucket(b.MaxCompletionTokens, []int64{64, 128, 256, 512, 1024, 2048, 4096, 8192}, "gt_8192")
}

// CompletionSizeBucket is the bounded metric label for a completion's size in tokens.
func CompletionSizeBucket(tokens int64, known bool) string {
	if !known {
		return "unknown"
	}
	return bucket(tokens, []int64{64, 256, 1024, 4096, 16384}, "gt_16384")
}

// Backoff after a provider 429.
const (
	backoffBase        = 2 * time.Second
	backoffCap         = 60 * time.Second
	backoffMaxExponent = 16
	// BackoffJitterMax is the upper bound of the jitter the caller draws for Backoff429.
	BackoffJitterMax = backoffBase / 2
)

// Backoff429 is the pause before the next attempt after a provider 429. attempt is the
// failed attempt's 1-based ordinal. A seconds-form Retry-After wins when hasRetryAfter is
// true and it is not negative; otherwise the delay doubles per attempt from two seconds and
// adds jitter, which the caller draws in [0, BackoffJitterMax]. The result never exceeds 60
// seconds or the remaining budget, and is zero when no budget remains.
func Backoff429(attempt int, retryAfter time.Duration, hasRetryAfter bool, remaining, jitter time.Duration) time.Duration {
	if remaining <= 0 {
		return 0
	}
	delay := retryAfter
	if !hasRetryAfter || retryAfter < 0 {
		exponent := min(max(attempt, 1)-1, backoffMaxExponent)
		delay = backoffBase<<exponent + jitter
	}
	return max(0, min(delay, backoffCap, remaining))
}

// pyTruthy is Python's truth test for a decoded JSON value.
func pyTruthy(v any) bool {
	switch value := v.(type) {
	case nil:
		return false
	case bool:
		return value
	case string:
		return value != ""
	case []any:
		return len(value) > 0
	case map[string]any:
		return len(value) > 0
	}
	return nonZeroNumber(v)
}

// FlexFirstLane reports whether a lane is in the flex-first set: the operator's list when
// one is configured, else the lanes that carry the default trait.
func FlexFirstLane(sw Switches, lane Lane) bool {
	if sw.FlexFirstOverride {
		return sw.FlexFirstLanes[lane.ID]
	}
	return lane.Traits.FlexFirstDefault
}

// FlexFacts are the facts Flex admission reads about one request.
type FlexFacts struct {
	Lane Lane
	// Provider is the provider about to be tried; Primary is the route's first provider.
	Provider ProviderRef
	Primary  ProviderRef
	Mode     CredentialMode
	// Capped is true when the request has a provider-attempt cap.
	Capped bool
	// Forwarded are the request's forwarded parameters.
	Forwarded map[string]any
}

// FlexFirstApplies reports whether the first attempt at this provider should use OpenAI's
// Flex tier with a short timeout, keeping a Standard attempt in reserve. Tool turns and
// callers that chose their own tier are left alone.
func FlexFirstApplies(sw Switches, f FlexFacts) bool {
	_, callerTier := f.Forwarded["service_tier"]
	return f.Provider.Provider == openAI &&
		FlexFirstLane(sw, f.Lane) &&
		!f.Lane.Traits.FlexFirstExcluded &&
		f.Mode != BYOK &&
		!f.Capped &&
		!callerTier &&
		!pyTruthy(f.Forwarded["tools"])
}

// BackgroundFlexApplies reports whether a request with a background budget may spend part
// of it on Flex before Standard. The outline and summary lanes each need their own switch;
// the others must be flex-first lanes. Only a non-streaming, tool-free Luna primary qualifies.
func BackgroundFlexApplies(sw Switches, pt PTPolicy, f FlexFacts) bool {
	switch f.Lane.Traits.BackgroundFlexGate {
	case FlexGateOutlineSwitch:
		if !sw.BackgroundOutlineFlex {
			return false
		}
	case FlexGateSummarySwitch:
		if !sw.BackgroundSummaryFlex {
			return false
		}
	case FlexGateNone, FlexGateFlexFirst:
		if !FlexFirstLane(sw, f.Lane) {
			return false
		}
	}
	_, callerTier := f.Forwarded["service_tier"]
	return f.Primary == pt.LunaFallback &&
		f.Mode != BYOK &&
		!f.Capped &&
		!pyTruthy(f.Forwarded["stream"]) &&
		!pyTruthy(f.Forwarded["tools"]) &&
		!callerTier
}

// FlexFirstTimeoutMs caps one flex-first attempt: the operator's override when set, else
// the lane's cap; never more than half the remaining budget and never below one millisecond.
func FlexFirstTimeoutMs(sw Switches, lane Lane, remainingMs int) int {
	limit := lane.Traits.FlexFirstTimeoutMs
	if sw.FlexFirstTimeoutMs > 0 {
		limit = sw.FlexFirstTimeoutMs
	}
	return max(1, min(limit, remainingMs/2))
}

// Background Flex bounds (executor.py).
const (
	// BackgroundFlexMaxBudgetMs is the largest caller budget that counts as a background budget.
	BackgroundFlexMaxBudgetMs = 110_000
	// BackgroundFlexMinAttemptMs is the least time worth starting a Flex attempt with.
	BackgroundFlexMinAttemptMs = 12_000
	// BackgroundFlexMaxAttempts bounds Flex attempts before Standard.
	BackgroundFlexMaxAttempts = 2
)

// RequestBudget is how a request's time is divided before the first attempt.
type RequestBudget struct {
	// BudgetMs is the whole request's deadline from now.
	BudgetMs int
	// EnforceDeadline is true when the caller supplied a background budget: every provider
	// call is then cut off at the deadline by the caller, not only by its own timeout.
	EnforceDeadline bool
	// FlexWindowMs is how long Flex may be tried before Standard; zero means no scoped Flex.
	FlexWindowMs int
	// LegacyFlexAllowed is true when the lane is not under scoped background Flex, so
	// flex-first may apply instead.
	LegacyFlexAllowed bool
}

// PlanBudget divides a request's time. The route's timeout is the budget, lowered to the
// caller's background budget when that is within (0, 110 s]. Scoped Flex gets the budget
// minus the lane's Standard reserve, and only when something is left after the reserve.
func PlanBudget(sw Switches, lane Lane, route Route, callerBudgetMs int, backgroundApplies bool) RequestBudget {
	plan := RequestBudget{BudgetMs: route.RequestMs}
	plan.EnforceDeadline = callerBudgetMs > 0 && callerBudgetMs <= BackgroundFlexMaxBudgetMs
	if plan.EnforceDeadline {
		plan.BudgetMs = min(plan.BudgetMs, callerBudgetMs)
	}
	scoped := lane.Traits.BackgroundFlexGate != FlexGateNone && sw.BackgroundFlexRetry
	plan.LegacyFlexAllowed = !scoped
	reserve := lane.Traits.BackgroundFlexReserveMs
	if plan.EnforceDeadline && scoped && backgroundApplies && plan.BudgetMs > reserve {
		plan.FlexWindowMs = plan.BudgetMs - reserve
	}
	return plan
}

// proactivityFramingTokens is added to the request's byte size as the bound on input tokens.
const proactivityFramingTokens = 4096

// ProactivityWorstCase is the most one budgeted attempt can cost, in micro-USD, rounded up.
// It bounds input tokens by the request's serialized bytes plus fixed framing, prices them
// at the dearer of the input and cache-write rates, and adds the output cap. denied is a
// closed reason ("unpriced") when the attempt cannot be priced; the caller must then refuse
// the attempt rather than reserve nothing.
//
// This function only computes the amount. The caller must reserve it atomically before the
// provider call and settle it afterwards; nothing here says that a balance has room.
func ProactivityWorstCase(card RateCard, found bool, serializedBytes, outputTokens int64, decisionModel bool) (microUSD int64, denied string) {
	if !found || serializedBytes < 0 || serializedBytes > maxTokens || outputTokens < 0 || outputTokens > maxTokens {
		return 0, "unpriced"
	}
	inputBound := serializedBytes + proactivityFramingTokens
	tier := card.Tier(inputBound)
	if !decisionModel && !tier.CacheWrite.Known {
		return 0, "unpriced"
	}
	inputRate := tier.Input
	if tier.CacheWrite.Known {
		inputRate = max(inputRate, tier.CacheWrite.MicroUSD)
	}
	numerator := inputBound*inputRate + outputTokens*tier.Output
	return (numerator + tokensPerMillion - 1) / tokensPerMillion, ""
}
