package rules

import "time"

// FlexStep is what follows a failed Flex attempt.
type FlexStep uint8

// The steps after a failed Flex attempt.
const (
	// FlexReturn hands the failure to the route's ordinary handling (NextStep).
	FlexReturn FlexStep = iota + 1
	// FlexTerminal ends the request with this failure: no Standard attempt, no other
	// provider, no other route. The Flex attempt may have been billed.
	FlexTerminal
	// FlexRetry waits and then tries Flex again if FlexWindowAllows, else Standard.
	FlexRetry
	// FlexStandard makes the Standard attempt now.
	FlexStandard
)

// FlexFailure describes a failed Flex attempt.
type FlexFailure struct {
	Class FailureClass
	// UpstreamStatus is the HTTP status the provider answered with, or 0 when it did not.
	UpstreamStatus int
	// UsageReported is true when the failure carried usage: the provider did billable work.
	UsageReported bool
	// Scoped is true for background Flex inside a Flex window, false for flex-first.
	Scoped bool
	// SingleDispatch is true when the caller asked for exactly one Flex dispatch.
	SingleDispatch bool
	// FlexAttempts counts the Flex attempts made so far, this one included.
	FlexAttempts int
	// RetryAfter is the provider's Retry-After; zero means it sent none.
	RetryAfter time.Duration
	// WindowLeft is the time left in the Flex window (scoped Flex only).
	WindowLeft time.Duration
	// Jitter is drawn by the caller in [0, BackoffJitterMax].
	Jitter time.Duration
}

// FlexWindowAllows reports whether enough of the Flex window is left to start a Flex attempt.
func FlexWindowAllows(windowLeft time.Duration) bool {
	return windowLeft >= BackgroundFlexMinAttemptMs*time.Millisecond
}

// AfterFlexFailure decides what follows a failed Flex attempt, and how long to wait first
// when the answer is FlexRetry.
//
// The Standard attempt is a second paid call, so it is made only when the Flex attempt is
// known not to have been billed. A timeout leaves that unknown and always ends the request.
// Inside a Flex window only a provider 429 that reported no usage counts as not billed: it
// may be retried on Flex once more when the backoff fits the window and honours the
// provider's Retry-After, and otherwise goes to Standard. Flex-first goes to Standard after
// any failure but a timeout.
func AfterFlexFailure(f FlexFailure) (step FlexStep, wait time.Duration) {
	if f.SingleDispatch {
		return FlexReturn, 0
	}
	rejected := f.Class == Provider429OmiPaid && f.UpstreamStatus == statusTooManyRequests
	if f.Class == TimeoutBeforeOutput || (f.Scoped && (f.UsageReported || !rejected)) {
		return FlexTerminal, 0
	}
	if !f.Scoped || f.FlexAttempts >= BackgroundFlexMaxAttempts {
		return FlexStandard, 0
	}
	slack := f.WindowLeft - BackgroundFlexMinAttemptMs*time.Millisecond
	delay := Backoff429(f.FlexAttempts, f.RetryAfter, f.RetryAfter > 0, slack, f.Jitter)
	if delay > 0 && delay < slack && f.RetryAfter <= delay {
		return FlexRetry, delay
	}
	return FlexStandard, 0
}
