package rules

import (
	"testing"
	"time"
)

func TestPlanBudget(t *testing.T) {
	c := testConfig()
	plain := c.Lanes[chatLane]
	scoped := c.Lanes[chatLane]
	scoped.Traits.BackgroundFlexGate, scoped.Traits.BackgroundFlexReserveMs = FlexGateFlexFirst, 40_000
	route := c.Routes[activeID]
	route.RequestMs = 120_000
	on, off := DefaultSwitches(), DefaultSwitches()
	off.BackgroundFlexRetry = false
	cases := []struct {
		name     string
		switches Switches
		lane     Lane
		callerMs int
		applies  bool
		want     RequestBudget
	}{
		{
			"without a caller budget the route's timeout is the budget",
			on, plain, 0, false, RequestBudget{BudgetMs: 120_000, LegacyFlexAllowed: true},
		},
		{
			"a background budget lowers the deadline and is enforced",
			on, plain, 60_000, false, RequestBudget{BudgetMs: 60_000, EnforceDeadline: true, LegacyFlexAllowed: true},
		},
		{
			"a caller budget above 110 seconds is not a background budget",
			on, plain, 110_001, false, RequestBudget{BudgetMs: 120_000, LegacyFlexAllowed: true},
		},
		{
			"a background budget never raises the route's timeout",
			on, plain, 110_000, false, RequestBudget{BudgetMs: 110_000, EnforceDeadline: true, LegacyFlexAllowed: true},
		},
		{
			"a scoped lane gets the budget minus its Standard reserve for Flex",
			on, scoped, 60_000, true, RequestBudget{BudgetMs: 60_000, EnforceDeadline: true, FlexWindowMs: 20_000},
		},
		{
			"a budget no larger than the reserve leaves no Flex window",
			on, scoped, 40_000, true, RequestBudget{BudgetMs: 40_000, EnforceDeadline: true},
		},
		{
			"a scoped lane whose request does not qualify gets no Flex of either kind",
			on, scoped, 60_000, false, RequestBudget{BudgetMs: 60_000, EnforceDeadline: true},
		},
		{
			"a scoped lane without a background budget gets no Flex window",
			on, scoped, 0, true, RequestBudget{BudgetMs: 120_000},
		},
		{
			"with the scoped switch off the lane falls back to flex-first",
			off, scoped, 60_000, true, RequestBudget{BudgetMs: 60_000, EnforceDeadline: true, LegacyFlexAllowed: true},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := PlanBudget(tc.switches, tc.lane, route, tc.callerMs, tc.applies); got != tc.want {
				t.Errorf("PlanBudget = %+v, want %+v", got, tc.want)
			}
		})
	}
}

func TestBackoff429(t *testing.T) {
	cases := []struct {
		name              string
		attempt           int
		retryAfter        time.Duration
		hasRetryAfter     bool
		remaining, jitter time.Duration
		want              time.Duration
	}{
		{"the first failure waits two seconds plus jitter", 1, 0, false, time.Minute, 300 * time.Millisecond, 2300 * time.Millisecond},
		{"each further failure doubles the wait", 3, 0, false, time.Minute, 0, 8 * time.Second},
		{"the wait never exceeds sixty seconds", 12, 0, false, time.Hour, time.Second, time.Minute},
		{"the wait never exceeds the remaining budget", 3, 0, false, 5 * time.Second, 0, 5 * time.Second},
		{"the provider's Retry-After replaces the doubling", 5, 3 * time.Second, true, time.Minute, time.Second, 3 * time.Second},
		{"a negative Retry-After is ignored", 1, -time.Second, true, time.Minute, 0, 2 * time.Second},
		{"with no budget left there is no wait", 1, 0, false, 0, 0, 0},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got := Backoff429(tc.attempt, tc.retryAfter, tc.hasRetryAfter, tc.remaining, tc.jitter)
			if got != tc.want {
				t.Errorf("Backoff429 = %s, want %s", got, tc.want)
			}
		})
	}
}

func TestApplyOutputBudgetDoesNotChangeItsInput(t *testing.T) {
	request := map[string]any{"temperature": json64(1)}
	capped, budget := ApplyOutputBudget(request, 512)
	if budget != (OutputBudget{Source: BudgetFromRoute, MaxCompletionTokens: 512}) {
		t.Errorf("budget = %+v", budget)
	}
	if _, changed := request["max_completion_tokens"]; changed {
		t.Error("the caller's request map was modified")
	}
	if capped["max_completion_tokens"] != json64(512) {
		t.Errorf("capped request = %v", capped)
	}
}

func TestProactivityWorstCase(t *testing.T) {
	card := testCards()[0]
	noWrite := card
	noWrite.CacheWrite = Rate{}
	cases := []struct {
		name          string
		card          RateCard
		found         bool
		bytes, output int64
		decisionModel bool
		wantMicroUSD  int64
		wantDenied    string
	}{
		{
			"input is priced at the dearer cache-write rate and the total rounds up",
			card, true, 1, 1, false, (4097*1_250_000 + 4_000_000 + 999_999) / 1_000_000, "",
		},
		{"a model with no rate card is refused, not reserved at zero", RateCard{}, false, 100, 10, false, 0, "unpriced"},
		{"a text model with no cache-write rate is refused", noWrite, true, 100, 10, false, 0, "unpriced"},
		{
			"the decision model is priced at its input rate when it has no cache-write rate",
			noWrite, true, 904, 0, true, 5000, "",
		},
		{"a negative size is refused", card, true, -1, 10, false, 0, "unpriced"},
		{"a size beyond the supported range is refused", card, true, 1 << 33, 10, false, 0, "unpriced"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			got, denied := ProactivityWorstCase(tc.card, tc.found, tc.bytes, tc.output, tc.decisionModel)
			if got != tc.wantMicroUSD || denied != tc.wantDenied {
				t.Errorf("ProactivityWorstCase = %d, %q; want %d, %q", got, denied, tc.wantMicroUSD, tc.wantDenied)
			}
		})
	}
}
