package rules_test

import (
	"math"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
)

// Reproduces check_rate_limit and its script, backend/database/redis_db.py:1141-1154,1210-1231,
// and the refusal at backend/utils/other/endpoints.py:782-790. Each recorded sequence is a
// list of request times; Python ran the real script on a real Redis.
func TestWindowAndDecideMatchPythonForEveryRecordedSequence(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	for _, seq := range v.RateLimit.Sequences {
		t.Run(seq.Name, func(t *testing.T) {
			t.Parallel()
			if got := rules.LimitKey(seq.Policy, "uid-test-vector-0"); got[:len(got)-1] != seq.RedisKey[:len(seq.RedisKey)-1] {
				t.Fatalf("key layout %q differs from Python's %q", got, seq.RedisKey)
			}
			var window rules.Window
			for i, step := range seq.Steps {
				if step.LoseExpiry {
					window.ExpiresAt = 0
				}
				var count, ttl int64
				window, count, ttl = window.Hit(step.At, seq.Window)
				if count != step.Count || ttl != step.TTL {
					t.Fatalf("step %d at %ds: count %d ttl %d, Redis had count %d ttl %d", i, step.At, count, ttl, step.Count, step.TTL)
				}
				decision := rules.Decide(count, ttl, seq.Max)
				if decision.Allowed != (step.Python.Status == 0) {
					t.Fatalf("step %d at %ds: allowed %v, Python status %d", i, step.At, decision.Allowed, step.Python.Status)
				}
				if decision.Allowed {
					continue
				}
				response := rules.RateLimited(decision.RetryAfter, seq.Max)
				if response.Status != step.Python.Status || !sameJSON(t, response.Body(), map[string]any{"detail": step.Python.Detail}) {
					t.Fatalf("step %d: the 429 differs from Python's", i)
				}
				if !sameJSON(t, response.Header, step.Python.Headers) {
					t.Fatalf("step %d: the 429 headers differ from Python's", i)
				}
			}
		})
	}
}

// Reproduces get_effective_limit, backend/utils/rate_limit_config.py:342-353.
func TestEffectiveMaxMatchesPython(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	if len(v.EffectiveLimit) == 0 {
		t.Fatal("no effective-limit vectors")
	}
	for _, tc := range v.EffectiveLimit {
		name := tc.Policy + " boost " + strconv.FormatFloat(tc.Boost, 'g', -1, 64)
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			if got := rules.EffectiveMax(tc.Base, tc.Boost, tc.Exempt); got != tc.Python {
				t.Fatalf("EffectiveMax(%d, %v, %v) = %d, Python %d", tc.Base, tc.Boost, tc.Exempt, got, tc.Python)
			}
		})
	}
}

func TestDecideRules(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name                 string
		current, ttl, max    int64
		allowed              bool
		remaining, retryWait int64
	}{
		{"the first request is allowed", 1, 60, 5, true, 4, 0},
		{"the request that reaches the maximum is allowed", 5, 30, 5, true, 0, 0},
		{"the request past the maximum is refused until the window ends", 6, 30, 5, false, 0, 30},
		{"a refusal never reports a negative wait", 9, -1, 5, false, 0, 0},
		{"an allowed request reports no wait", 2, 59, 5, true, 3, 0},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := rules.Decide(tc.current, tc.ttl, tc.max)
			if got.Allowed != tc.allowed || got.Remaining != tc.remaining || got.RetryAfter != tc.retryWait {
				t.Fatalf("got %+v", got)
			}
		})
	}
}

// Reproduces the two outage outcomes and the missing-subject refusals,
// backend/utils/other/endpoints.py:770-777,794-805.
func TestLimiterOutageAndMissingSubjectMatchPython(t *testing.T) {
	t.Parallel()
	v := loadVectors(t)
	if v.RateLimit.Outage.FailOpen.Status != 0 {
		t.Fatal("Python no longer allows a fail-open route during an outage: OutageAllow must change with it")
	}
	closed := rules.LimiterUnavailable()
	if closed.Status != v.RateLimit.Outage.FailClosed.Status || !sameJSON(t, closed.Body(), map[string]any{"detail": v.RateLimit.Outage.FailClosed.Detail}) {
		t.Fatal("the fail-closed 503 differs from Python's")
	}
	for _, tc := range v.RateLimit.Subjects {
		if tc.Python.Status == 0 {
			continue
		}
		subject := rules.SubjectAppKey
		if tc.Context.AppID == "" && tc.Context.KeyID == "" {
			subject = rules.SubjectUID
		}
		response := rules.SubjectMissing(subject)
		if response.Status != tc.Python.Status || !sameJSON(t, response.Body(), map[string]any{"detail": tc.Python.Detail}) {
			t.Fatalf("missing subject for %+v differs from Python's %d", tc.Context, tc.Python.Status)
		}
	}
}

// Python's int has no ceiling; Go's int64 does. Past it the maximum clamps, never wraps.
func TestEffectiveMaxClampsInsteadOfWrapping(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		base  int
		boost float64
		want  int64
	}{
		{120, 1e17, math.MaxInt64},
		{1, 9.3e18, math.MaxInt64},
		{1, math.NaN(), math.MaxInt64},
		{1, 9e18, 9e18},
		{120, 1e6, 120_000_000},
	} {
		if got := rules.EffectiveMax(tc.base, tc.boost, false); got != tc.want {
			t.Errorf("EffectiveMax(%d, %v) = %d, want %d", tc.base, tc.boost, got, tc.want)
		}
	}
}
