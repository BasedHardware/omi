package main

import (
	"encoding/json"
	"maps"
	"math"
	"os"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The exempt list is Python's default, read from the source the serving backend runs.
func TestBoostExemptIsPythonsDefault(t *testing.T) {
	src, err := os.ReadFile("../../../backend/utils/rate_limit_config.py")
	if err != nil {
		t.Fatal(err)
	}
	block := regexp.MustCompile(`(?s)\n_BOOST_EXEMPT_DEFAULT = \((.*?)\)\n`).FindSubmatch(src)
	if block == nil {
		t.Fatal("_BOOST_EXEMPT_DEFAULT not found in rate_limit_config.py")
	}
	var joined strings.Builder
	for _, part := range regexp.MustCompile(`"([^"]*)"`).FindAllSubmatch(block[1], -1) {
		joined.Write(part[1])
	}
	python := strings.Split(joined.String(), ",")
	slices.Sort(python)
	if got := slices.Sorted(maps.Keys(boostExempt)); !slices.Equal(got, python) {
		t.Fatalf("boostExempt %v, Python's default %v: copy Python's list", got, python)
	}
}

func TestRateLimitBoostFlag(t *testing.T) {
	const units = "--allowlist=desktop,updates"
	opt, err := parseArgs([]string{"--mode=read-only", units, "--rate-limit-boost=100"})
	if err != nil || opt.boost != 100 {
		t.Fatalf("boost %+v, %v", opt, err)
	}
	if opt, err := parseArgs([]string{"--mode=read-only", units}); err != nil || opt.boost != 0 {
		t.Fatalf("unset boost %+v, %v", opt, err)
	}
	if _, err := parseArgs([]string{"--mode=read-only", units, "--rate-limit-boost=1000001"}); err == nil || !strings.Contains(err.Error(), "ceiling of 1e+06") {
		t.Errorf("a boost above the ceiling: %v", err)
	}
	if opt, err := parseArgs([]string{"--mode=read-only", units, "--rate-limit-boost=1e6"}); err != nil || opt.boost != maxBoost {
		t.Errorf("the ceiling itself: %+v, %v", opt, err)
	}
	for _, value := range []string{"0", "-1", "NaN", "+Inf", "abc", "", "1e17"} {
		if _, err := parseArgs([]string{"--mode=read-only", units, "--rate-limit-boost=" + value}); err == nil {
			t.Errorf("accepted --rate-limit-boost=%q", value)
		}
	}
	if _, err := parseArgs([]string{"--mode=read-only", units, "--unknown-sensitive-flag=secret"}); err == nil || strings.Contains(err.Error(), "sensitive") || strings.Contains(err.Error(), "secret") {
		t.Errorf("an unknown flag's error must not echo argv: %v", err)
	}
	if _, err := parseArgs([]string{"--mode=read-only", units, "--rate-limit-boost=2", "--rate-limit-boost=3"}); err == nil {
		t.Error("accepted a repeated boost")
	}
}

// Python's recorded get_effective_limit answers (internal/platform/apix/testdata), replayed
// through apid's limiter with its own exempt list.
func TestEffectiveMaxMatchesPythonVectors(t *testing.T) {
	data, err := os.ReadFile("../../internal/platform/apix/testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		EffectiveLimit []struct {
			Policy string  `json:"policy"`
			Base   int     `json:"base"`
			Boost  float64 `json:"boost"`
			Exempt bool    `json:"exempt"`
			Python int64   `json:"python"`
		} `json:"effective_limit"`
	}
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	seen := map[bool]bool{}
	for _, tc := range v.EffectiveLimit {
		if tc.Boost <= 0 { // the flag refuses it; Python's max(1, ...) is covered by rules
			continue
		}
		if boostExempt[tc.Policy] != tc.Exempt {
			t.Fatalf("%s: exempt %v here, %v in Python", tc.Policy, boostExempt[tc.Policy], tc.Exempt)
		}
		seen[tc.Exempt] = true
		b := &batch{boost: tc.Boost}
		if got := b.effectiveMax(apix.RateLimit{Name: tc.Policy, Max: tc.Base}); got != tc.Python {
			t.Errorf("%s base %d boost %v: %d, Python %d", tc.Policy, tc.Base, tc.Boost, got, tc.Python)
		}
	}
	if !seen[true] || !seen[false] {
		t.Fatal("the vectors need boosted and exempt policies")
	}
	// The waves' own policies at the production boost (backend revision backend-p715f3b8-04994).
	prod := &batch{boost: 100}
	for _, tc := range []struct {
		name string
		base int
		want int64
	}{{"knowledge_graph:canonical", 120, 12000}, {"review:read", 120, 12000}, {"proactivity:api", 120, 12000}, {"static_map:get", 240, 240},
		{"mcp:read", 300, 300}, {"mcp:sse", 2000, 2000}, {"realtime:session", 360, 360}} {
		if got := prod.effectiveMax(apix.RateLimit{Name: tc.name, Max: tc.base}); got != tc.want {
			t.Errorf("%s at boost 100: %d, Python %d", tc.name, got, tc.want)
		}
	}
	if got := (&batch{}).effectiveMax(apix.RateLimit{Name: "review:read", Max: 120}); got != 120 {
		t.Errorf("unset boost: %d, Python's default 1.0 serves 120", got)
	}
}

func TestBatchTakeReportsTheBoostedMax(t *testing.T) {
	b := &batch{redis: redistest.Open(t, os.Getenv), boost: 100}
	ctx := t.Context()
	for _, tc := range []struct {
		name string
		base int
		want int64
	}{{"review:read", 120, 12000}, {"static_map:get", 240, 240},
		{"mcp:read", 300, 300}, {"mcp:sse", 2000, 2000}} {
		limit := apix.RateLimit{Name: tc.name, Window: time.Hour, Max: tc.base}
		got, err := b.Take(ctx, limit, redistest.Unique(t, "apid-boost-"))
		if err != nil || got.Max != tc.want || got.Current != 1 {
			t.Fatalf("%s: %+v, %v", tc.name, got, err)
		}
	}
}

// Every base limit apid declares, at the largest boost the flag accepts, stays far inside int64:
// a future policy with a huge base fails here instead of overflowing.
func TestNoDeclaredLimitOverflowsAtTheBoostCeiling(t *testing.T) {
	reg := registeredUnits()
	var names []string
	for _, d := range reg {
		names = append(names, d.Declaration.Name)
	}
	selected, err := reg.resolve(ModeFull, names)
	if err != nil {
		t.Fatal(err)
	}
	largest := 0
	for _, d := range selected {
		for _, r := range d.Declaration.Routes {
			largest = max(largest, r.Policy.RateLimit.Max)
		}
	}
	if largest == 0 {
		t.Fatal("no declared rate limits")
	}
	if product := float64(largest) * maxBoost; product >= math.MaxInt64/1024 {
		t.Fatalf("base %d x ceiling %v = %v leaves no room in int64", largest, maxBoost, product)
	}
	if got := (&batch{boost: maxBoost}).effectiveMax(apix.RateLimit{Name: "review:read", Max: largest}); got != int64(largest)*int64(maxBoost) {
		t.Fatalf("largest base at the ceiling: %d", got)
	}
}
