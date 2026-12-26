package pushdfcm

import (
	"context"
	"errors"
	"net"
	"net/http"
	"strings"
	"time"
)

// retryable is urllib3's Retry.is_retry for firebase_admin's status_forcelist [500, 503].
func retryable(status int, header http.Header) bool {
	if status == http.StatusInternalServerError || status == http.StatusServiceUnavailable {
		return true
	}
	has := header.Get("Retry-After") != ""
	return has && (status == http.StatusRequestEntityTooLarge || status == http.StatusTooManyRequests)
}

// backoff is urllib3's get_backoff_time with backoff_factor 0.5: nothing after the first
// error, then 0.5·2^(n−1) s, at most 120 s.
func backoff(consecutive int) time.Duration {
	if consecutive <= 1 {
		return 0
	}
	return min(time.Duration(500<<(consecutive-1))*time.Millisecond, 120*time.Second)
}

// retryAfter is urllib3's parse_retry_after: whole seconds or an HTTP date, never negative,
// at most six hours. InvalidHeader terminates the attempt.
func retryAfter(value string, now time.Time) (time.Duration, bool) {
	value = strings.TrimSpace(value)
	if value == "" {
		return 0, true
	}
	var delay time.Duration
	if strings.Trim(value, "0123456789") == "" {
		seconds := 0
		for _, r := range value {
			seconds = min(seconds*10+int(r-'0'), 21600)
		}
		delay = time.Duration(seconds) * time.Second
	} else if at, err := http.ParseTime(value); err == nil {
		delay = at.Sub(now)
	} else {
		return 0, false
	}
	return min(max(delay, 0), 6*time.Hour), true
}

// transportCode is firebase_admin's handle_requests_error for a request with no response.
func dialFailure(err error) bool {
	op, ok := errors.AsType[*net.OpError](err)
	return ok && op.Op == "dial"
}

func transportCode(err error) string {
	if errors.Is(err, context.DeadlineExceeded) {
		return "DEADLINE_EXCEEDED"
	}
	return "UNAVAILABLE"
}
