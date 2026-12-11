package apiratelimit_test

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apiratelimit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// recorded is the rate-limit part of apix/testdata/python_vectors.json: what Python's
// _enforce_rate_limit did against a real Redis, step by step.
type recorded struct {
	RateLimit struct {
		Script    string `json:"script"`
		Sequences []struct {
			Name   string `json:"name"`
			Policy string `json:"policy"`
			Max    int    `json:"max"`
			Window int64  `json:"window"`
			Steps  []struct {
				At         int64 `json:"at"`
				LoseExpiry bool  `json:"lose_expiry"`
				Count      int64 `json:"count"`
				TTL        int64 `json:"ttl"`
				Python     struct {
					Status  int               `json:"status"`
					Detail  any               `json:"detail"`
					Headers map[string]string `json:"headers"`
				} `json:"python"`
			} `json:"steps"`
		} `json:"sequences"`
	} `json:"rate_limit"`
	EffectiveLimit []struct {
		Policy string  `json:"policy"`
		Base   int     `json:"base"`
		Boost  float64 `json:"boost"`
		Exempt bool    `json:"exempt"`
		Python int64   `json:"python"`
	} `json:"effective_limit"`
}

func loadRecorded(t *testing.T) recorded {
	t.Helper()
	data, err := os.ReadFile("../../platform/apix/testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v recorded
	if err := json.Unmarshal(data, &v); err != nil || len(v.RateLimit.Sequences) == 0 || len(v.EffectiveLimit) == 0 {
		t.Fatalf("python_vectors.json has no rate-limit vectors (%v)", err)
	}
	return v
}

func open(t *testing.T, cfg apiratelimit.Config) (*redisx.Client, *apiratelimit.Limiter) {
	t.Helper()
	client := redistest.Open(t, os.Getenv)
	limiter, err := apiratelimit.New(client, cfg)
	if err != nil {
		t.Fatal(err)
	}
	return client, limiter
}

func do(t *testing.T, client *redisx.Client, args ...string) redisx.Value {
	t.Helper()
	reply, err := client.Do(t.Context(), args...)
	if err != nil {
		t.Fatalf("%s: %v", args[0], err)
	}
	return reply
}

// The script is _RATE_LIMIT_LUA, backend/database/redis_db.py:1141-1154, byte for byte:
// the text the recorder read from the running Python module, and the text in the source.
func TestScriptIsPythonsScript(t *testing.T) {
	t.Parallel()
	if recordedScript := loadRecorded(t).RateLimit.Script; recordedScript != apiratelimit.Script {
		t.Fatalf("Script differs from the one Python ran when the vectors were recorded:\n%q\n%q", apiratelimit.Script, recordedScript)
	}
	source := pythonSource(t, "backend", "database", "redis_db.py")
	if !strings.Contains(source, `_RATE_LIMIT_LUA = r.register_script("""`+apiratelimit.Script+`""")`) {
		t.Fatal("backend/database/redis_db.py no longer holds this script: Python and Go would count differently")
	}
}

// pythonSource reads a file of the Python backend from the repository this test runs in.
func pythonSource(t *testing.T, path ...string) string {
	t.Helper()
	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}
	for ; ; dir = filepath.Dir(dir) {
		source, readErr := os.ReadFile(filepath.Join(append([]string{dir}, path...)...))
		if readErr == nil {
			return string(source)
		}
		if dir == filepath.Dir(dir) {
			t.Fatalf("%s not found above the test directory", filepath.Join(path...))
		}
	}
}

// DefaultBoostExempt is _BOOST_EXEMPT_DEFAULT, backend/utils/rate_limit_config.py:78-84,
// name for name and in order: the policies whose limits are decisions and are never boosted.
func TestDefaultBoostExemptIsPythonsDefault(t *testing.T) {
	t.Parallel()
	source := pythonSource(t, "backend", "utils", "rate_limit_config.py")
	_, rest, found := strings.Cut(source, "_BOOST_EXEMPT_DEFAULT = (\n")
	literal, _, closed := strings.Cut(rest, "\n)")
	if !found || !closed {
		t.Fatal("backend/utils/rate_limit_config.py no longer declares _BOOST_EXEMPT_DEFAULT as expected")
	}
	var joined strings.Builder
	for line := range strings.SplitSeq(literal, "\n") {
		joined.WriteString(strings.Trim(strings.TrimSpace(line), `"`))
	}
	python := strings.Split(joined.String(), ",")
	if got := apiratelimit.DefaultBoostExempt(); !slices.Equal(got, python) {
		t.Fatalf("DefaultBoostExempt differs from Python's default:\nGo     %v\nPython %v", got, python)
	}
	// Each call returns its own slice: a caller that edits it changes nobody else's list.
	first := apiratelimit.DefaultBoostExempt()
	first[0] = "edited"
	if apiratelimit.DefaultBoostExempt()[0] == "edited" {
		t.Fatal("DefaultBoostExempt returns a shared slice")
	}
}

// Reproduces check_rate_limit and _enforce_rate_limit (backend/database/redis_db.py:1210-1231,
// backend/utils/other/endpoints.py:754-791) against a real Redis for every recorded
// sequence. Time passes the way the recorder made it pass: by setting the key's remaining
// lifetime before each step. Count, TTL, the decision and the 429's numbers must be
// Python's.
func TestTakeMatchesPythonForEveryRecordedSequence(t *testing.T) {
	t.Parallel()
	client, limiter := open(t, apiratelimit.Config{Boost: 1})
	for _, sequence := range loadRecorded(t).RateLimit.Sequences {
		t.Run(sequence.Name, func(t *testing.T) {
			t.Parallel()
			limit := apix.RateLimit{
				Name: sequence.Policy, Subject: apix.SubjectUID, Max: sequence.Max,
				Window: time.Duration(sequence.Window) * time.Second, Outage: apix.OutageAllow,
			}
			subject := redistest.Unique(t, "uid-test")
			key := "rl:" + sequence.Policy + ":" + subject // Python's key: rl:{policy}:{key}
			expiresAt, running := int64(0), false
			for i, step := range sequence.Steps {
				exists := do(t, client, "EXISTS", key).Int == 1
				if running {
					switch {
					case step.At >= expiresAt:
						do(t, client, "DEL", key)
						running, exists = false, false
					case exists:
						do(t, client, "EXPIRE", key, strconv.FormatInt(expiresAt-step.At, 10))
					}
				}
				if step.LoseExpiry {
					do(t, client, "PERSIST", key)
					running = false
				}
				count, err := limiter.Take(t.Context(), limit, subject)
				if err != nil {
					t.Fatalf("step %d: %v", i, err)
				}
				if !exists || !running {
					expiresAt, running = step.At+count.TTLSeconds, true
				}
				if count.Current != step.Count || count.TTLSeconds != step.TTL || count.Max != int64(sequence.Max) || count.Shadow {
					t.Fatalf("step %d (t=%ds): Go %+v, Python count=%d ttl=%d", i, step.At, count, step.Count, step.TTL)
				}
				decision := rules.Decide(count.Current, count.TTLSeconds, count.Max)
				if decision.Allowed != (step.Python.Status == 0) {
					t.Fatalf("step %d: Go allowed=%v, Python status %d", i, decision.Allowed, step.Python.Status)
				}
				if !decision.Allowed {
					refusal := rules.RateLimited(decision.RetryAfter, count.Max)
					if refusal.Status != step.Python.Status || refusal.Detail != step.Python.Detail {
						t.Fatalf("step %d: Go %d %v, Python %d %v", i, refusal.Status, refusal.Detail, step.Python.Status, step.Python.Detail)
					}
					for name, want := range step.Python.Headers {
						if refusal.Header[name] != want {
							t.Fatalf("step %d: %s = %q, Python %q", i, name, refusal.Header[name], want)
						}
					}
				}
			}
			if stored := do(t, client, "GET", key); stored.Str != strconv.FormatInt(sequence.Steps[len(sequence.Steps)-1].Count, 10) {
				t.Fatalf("the counter is not under Python's key %s (GET = %+v)", key, stored)
			}
			do(t, client, "DEL", key)
		})
	}
}

// Reproduces get_effective_limit, backend/utils/rate_limit_config.py:342-353: the boost
// multiplies the maximum, never below one, and never for an exempt policy.
func TestBoostAndExemptionMatchPython(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	for i, tc := range loadRecorded(t).EffectiveLimit {
		cfg := apiratelimit.Config{Boost: tc.Boost}
		if tc.Exempt {
			cfg.BoostExempt = []string{tc.Policy}
		}
		limiter, err := apiratelimit.New(client, cfg)
		if tc.Boost == 0 {
			// Python reads RATE_LIMIT_BOOST=0 as "one request per window". In Go a zero
			// Boost is an unset field and is refused; rules.EffectiveMax still has Python's
			// arithmetic for it (TestEffectiveMaxMatchesPython).
			if err == nil {
				t.Errorf("case %d: New accepted a zero boost", i)
			}
			continue
		}
		if err != nil {
			t.Fatalf("case %d: %v", i, err)
		}
		limit := apix.RateLimit{Name: tc.Policy, Subject: apix.SubjectUID, Max: tc.Base, Window: time.Minute, Outage: apix.OutageAllow}
		count, err := limiter.Take(t.Context(), limit, redistest.Unique(t, "uid-test"))
		if err != nil {
			t.Fatal(err)
		}
		if count.Max != tc.Python {
			t.Errorf("base %d boost %v exempt %v: Go max %d, Python %d", tc.Base, tc.Boost, tc.Exempt, count.Max, tc.Python)
		}
	}
	for _, boost := range []float64{-1, 0, nan()} {
		if _, err := apiratelimit.New(client, apiratelimit.Config{Boost: boost}); err == nil {
			t.Errorf("New accepted boost %v", boost)
		}
	}
	if _, err := apiratelimit.New(nil, apiratelimit.Config{Boost: 1}); err == nil {
		t.Error("New accepted a nil client")
	}
}

func nan() float64 {
	zero := 0.0
	return zero / zero
}

// Shadow mode (RATE_LIMIT_SHADOW_MODE, backend/utils/rate_limit_config.py:48) is reported
// with the count, and the count is still kept.
func TestShadowIsReportedAndStillCounts(t *testing.T) {
	t.Parallel()
	_, limiter := open(t, apiratelimit.Config{Boost: 1, Shadow: true})
	limit := apix.RateLimit{Name: "things:shadow", Subject: apix.SubjectUID, Max: 1, Window: time.Minute, Outage: apix.OutageAllow}
	subject := redistest.Unique(t, "uid-test")
	for want := int64(1); want <= 3; want++ {
		count, err := limiter.Take(t.Context(), limit, subject)
		if err != nil || !count.Shadow || count.Current != want {
			t.Fatalf("take %d: %+v (%v)", want, count, err)
		}
	}
}

// Python and Go replicas serving one policy spend one budget: two limiters on one Redis
// share the counter, and two subjects never do.
func TestTwoLimitersShareOneCounterPerSubject(t *testing.T) {
	t.Parallel()
	_, first := open(t, apiratelimit.Config{Boost: 1})
	_, second := open(t, apiratelimit.Config{Boost: 1})
	limit := apix.RateLimit{Name: "things:shared", Subject: apix.SubjectUID, Max: 5, Window: time.Minute, Outage: apix.OutageAllow}
	subject, other := redistest.Unique(t, "uid-test"), redistest.Unique(t, "uid-test")
	a, errA := first.Take(t.Context(), limit, subject)
	b, errB := second.Take(t.Context(), limit, subject)
	c, errC := second.Take(t.Context(), limit, other)
	if errA != nil || errB != nil || errC != nil {
		t.Fatal(errA, errB, errC)
	}
	if a.Current != 1 || b.Current != 2 || c.Current != 1 {
		t.Fatalf("counts %d, %d and %d: want 1, 2 on the shared subject and 1 on the other", a.Current, b.Current, c.Current)
	}
}

// A key that does not hold a counter is an error, never a count.
func TestTakeReturnsAnErrorForAKeyThatIsNotACounter(t *testing.T) {
	t.Parallel()
	client, limiter := open(t, apiratelimit.Config{Boost: 1})
	limit := apix.RateLimit{Name: "things:broken", Subject: apix.SubjectUID, Max: 5, Window: time.Minute, Outage: apix.OutageRefuse}
	subject := redistest.Unique(t, "uid-test")
	do(t, client, "SET", "rl:things:broken:"+subject, "not-a-number", "EX", "60")
	if count, err := limiter.Take(t.Context(), limit, subject); err == nil {
		t.Fatalf("a non-counter key read as %+v", count)
	}
}

// An unreachable Redis is an error (the shell then applies the route's Outage), and not ready.
func TestTakeAndReadyReturnAnErrorWhenRedisIsDown(t *testing.T) {
	t.Parallel()
	client, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1"})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := client.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	limiter, err := apiratelimit.New(client, apiratelimit.Config{Boost: 1})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	limit := apix.RateLimit{Name: "things:down", Subject: apix.SubjectUID, Max: 5, Window: time.Minute, Outage: apix.OutageRefuse}
	if count, err := limiter.Take(ctx, limit, "uid-test-1"); err == nil {
		t.Fatalf("an unreachable Redis read as %+v", count)
	}
	if err := limiter.Ready(ctx); err == nil {
		t.Fatal("Ready reported an unreachable Redis as ready")
	}
}

func TestReadyAnswersOnALiveRedis(t *testing.T) {
	t.Parallel()
	_, limiter := open(t, apiratelimit.Config{Boost: 1})
	if err := limiter.Ready(t.Context()); err != nil {
		t.Fatal(err)
	}
}
