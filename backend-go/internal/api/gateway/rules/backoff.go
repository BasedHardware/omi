package rules

import (
	"math"
	"time"
)

// The provider 429 backoff. The route's request deadline stays the total budget, so an
// interactive lane can not be held past the deadline it already had.
const (
	backoffBase = 2 * time.Second
	backoffCap  = 60 * time.Second
)

// Backoff is the pause before the next attempt after a provider 429.
//
// attempt is the failed attempt's ordinal, from 1. A seconds-form Retry-After wins when the
// provider sent one. Otherwise the pause is base*2^(attempt-1) plus jitter, where jitter is
// a caller-supplied draw in [0, 1) scaled to half the base. The result never exceeds sixty
// seconds or the time left before the request deadline.
func Backoff(attempt int, fault ProviderFault, remaining time.Duration, jitter float64) time.Duration {
	if remaining <= 0 {
		return 0
	}
	var delay time.Duration
	if fault.HasRetryAfter && fault.RetryAfterSeconds >= 0 {
		delay = seconds(fault.RetryAfterSeconds)
	} else {
		exponent := min(max(attempt, 1)-1, 16)
		delay = backoffBase<<exponent + time.Duration(jitter*float64(backoffBase/2))
	}
	return max(0, min(delay, backoffCap, remaining))
}

// ShouldPause reports whether a failed attempt is followed by a pause: only a managed 429
// that will be retried waits. Every other retryable failure is retried at once.
func ShouldPause(fault ProviderFault, attempt, maxAttempts int) bool {
	return fault.Class == Provider429OmiPaid && attempt < maxAttempts
}

func seconds(s float64) time.Duration {
	if s >= math.MaxInt64/float64(time.Second) {
		return backoffCap
	}
	return time.Duration(s * float64(time.Second))
}
