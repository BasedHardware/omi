package rules_test

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
)

func freePlan() rules.Plan {
	return rules.Plan{Profile: rules.ProfileFree, Defaults: rules.Limits{MonthlyCalls: new(int64(0)), MaxDurationSeconds: new(int64(300))}}
}

func paidPlan() rules.Plan { return rules.Plan{Profile: rules.ProfilePaid} }

func same(a, b *int64) bool { return (a == nil) == (b == nil) && (a == nil || *a == *b) }

func TestEffectiveOverlaysOnlyTheKnownFieldsOfThePlansOwnProfile(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		plan   rules.Plan
		config map[string]any
		want   rules.Limits
	}{
		"no document keeps the catalog limits": {freePlan(), nil, freePlan().Defaults},
		"an override of another profile is not applied": {freePlan(),
			map[string]any{"paid_plan": map[string]any{"monthly_call_limit": int64(9)}}, freePlan().Defaults},
		"a sent field replaces the catalog value and the others stay": {freePlan(),
			map[string]any{"free_plan": map[string]any{"monthly_call_limit": int64(3)}},
			rules.Limits{MonthlyCalls: new(int64(3)), MaxDurationSeconds: new(int64(300))}},
		"a null clears a limit": {freePlan(),
			map[string]any{"free_plan": map[string]any{"max_duration_seconds": nil, "monthly_call_limit": nil}},
			rules.Limits{}},
		"an unknown field is ignored": {freePlan(),
			map[string]any{"free_plan": map[string]any{"monthly_limit": int64(3)}}, freePlan().Defaults},
		"an override that is not a map is ignored": {freePlan(), map[string]any{"free_plan": "3"}, freePlan().Defaults},
		"a whole float is a whole number": {paidPlan(),
			map[string]any{"paid_plan": map[string]any{"max_duration_seconds": float64(600)}},
			rules.Limits{MaxDurationSeconds: new(int64(600))}},
		"countries are taken as listed": {freePlan(),
			map[string]any{"free_plan": map[string]any{"allowed_countries": []any{"us", "GB"}}},
			rules.Limits{MonthlyCalls: new(int64(0)), MaxDurationSeconds: new(int64(300)), AllowedCountries: []string{"us", "GB"}}},
		"null countries mean no allowlist": {freePlan(),
			map[string]any{"free_plan": map[string]any{"allowed_countries": nil}}, freePlan().Defaults},
	} {
		got, err := rules.Effective(c.plan, c.config)
		if err != nil || !same(got.MonthlyCalls, c.want.MonthlyCalls) ||
			!same(got.MaxDurationSeconds, c.want.MaxDurationSeconds) || !slices.Equal(got.AllowedCountries, c.want.AllowedCountries) {
			t.Errorf("%s: Effective = %+v, %v", name, got, err)
		}
	}
}

func TestEffectiveRefusesAnOverrideOfTheWrongType(t *testing.T) {
	t.Parallel()
	for name, override := range map[string]map[string]any{
		"a limit that is text":          {"monthly_call_limit": "3"},
		"a limit that is a fraction":    {"max_duration_seconds": 2.5},
		"a limit that is a boolean":     {"monthly_call_limit": true},
		"countries that are not a list": {"allowed_countries": "US"},
		"a country that is not text":    {"allowed_countries": []any{"US", int64(1)}},
	} {
		if _, err := rules.Effective(freePlan(), map[string]any{"free_plan": override}); !errors.Is(err, rules.ErrConfigMalformed) {
			t.Errorf("%s: err = %v, want ErrConfigMalformed", name, err)
		}
	}
}

func TestTheGateAdmitsPaidPlansAndFreePlansWithCallsLeft(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		quota rules.Quota
		want  rules.Access
	}{
		"a paid plan always passes":                           {rules.Quota{Paid: true, MonthlyLimit: new(int64(0)), Used: 99}, rules.AccessGranted},
		"a free plan with no limit passes":                    {rules.Quota{}, rules.AccessGranted},
		"a free plan with calls left passes":                  {rules.Quota{MonthlyLimit: new(int64(3)), Used: 2}, rules.AccessGranted},
		"a free plan at its limit is exhausted":               {rules.Quota{MonthlyLimit: new(int64(3)), Used: 3}, rules.AccessExhausted},
		"a free plan past its limit is exhausted":             {rules.Quota{MonthlyLimit: new(int64(3)), Used: 7}, rules.AccessExhausted},
		"a free plan with a zero limit needs a paid plan":     {rules.Quota{MonthlyLimit: new(int64(0))}, rules.AccessPaidOnly},
		"a free plan with a negative limit needs a paid plan": {rules.Quota{MonthlyLimit: new(int64(-1))}, rules.AccessPaidOnly},
	} {
		if got := rules.Gate(c.quota); got != c.want || c.quota.HasAccess() != (c.want == rules.AccessGranted) {
			t.Errorf("%s: Gate = %v, want %v", name, got, c.want)
		}
	}
}

func TestADestinationIsAllowedOnPaidPlansAndInsideAFreePlansAllowlist(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		quota rules.Quota
		to    string
		want  bool
	}{
		"a paid plan may call anywhere":                      {rules.Quota{Paid: true, AllowedCountries: []string{"GB"}}, "+97150000000", true},
		"no allowlist allows everything":                     {rules.Quota{}, "+97150000000", true},
		"an allowed country is allowed":                      {rules.Quota{AllowedCountries: []string{"GB"}}, "+442079460000", true},
		"the allowlist is case blind":                        {rules.Quota{AllowedCountries: []string{"gb"}}, "+442079460000", true},
		"plus one passes when either of its countries is in": {rules.Quota{AllowedCountries: []string{"CA"}}, "+15550100001", true},
		"a country outside the list is refused":              {rules.Quota{AllowedCountries: []string{"US"}}, "+442079460000", false},
		"an unknown prefix is refused when a list exists":    {rules.Quota{AllowedCountries: []string{"US"}}, "+97150000000", false},
	} {
		if got := rules.DestinationAllowed(c.quota, c.to); got != c.want {
			t.Errorf("%s: DestinationAllowed = %v, want %v", name, got, c.want)
		}
	}
}

func TestOnlyAFreePlanWithAFiniteLimitReservesAndASlotIsKeptOnlyWithinTheLimit(t *testing.T) {
	t.Parallel()
	if rules.NeedsReservation(rules.Quota{Paid: true, MonthlyLimit: new(int64(3))}) || rules.NeedsReservation(rules.Quota{}) ||
		!rules.NeedsReservation(rules.Quota{MonthlyLimit: new(int64(3))}) {
		t.Fatal("only a free plan with a finite limit reserves")
	}
	for name, c := range map[string]struct {
		after, limit int64
		want         bool
	}{
		"the first of three is kept":      {1, 3, true},
		"the third of three is kept":      {3, 3, true},
		"a fourth of three is given back": {4, 3, false},
		"a zero limit keeps nothing":      {1, 0, false},
	} {
		if got := rules.Reserved(c.after, c.limit); got != c.want {
			t.Errorf("%s: Reserved = %v", name, got)
		}
	}
}

func TestTheTimeLimitIsThePlansPositiveMaximumOrNone(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		quota rules.Quota
		want  int64
	}{
		"no maximum is no limit":       {rules.Quota{}, 0},
		"a zero maximum is no limit":   {rules.Quota{MaxDurationSeconds: new(int64(0))}, 0},
		"a negative maximum is none":   {rules.Quota{MaxDurationSeconds: new(int64(-5))}, 0},
		"a positive maximum is itself": {rules.Quota{MaxDurationSeconds: new(int64(300))}, 300},
	} {
		if got := rules.TimeLimit(c.quota); got != c.want {
			t.Errorf("%s: TimeLimit = %d", name, got)
		}
	}
}

func TestTheMonthsCounterKeyAndResetFollowTheUTCMonth(t *testing.T) {
	t.Parallel()
	december := time.Date(2026, 12, 31, 23, 59, 59, 0, time.UTC)
	if key := rules.UsageKey("uid-test-1", december); key != "phone_call_usage:uid-test-1:2026-12" {
		t.Fatalf("key = %s", key)
	}
	if got := rules.ResetEpoch(december); got != time.Date(2027, 1, 1, 0, 0, 0, 0, time.UTC).Unix() {
		t.Fatalf("December resets at the new year, got %d", got)
	}
	// 23:30 on 31 March in New York is already April in UTC.
	eastern := time.Date(2026, 3, 31, 23, 30, 0, 0, time.FixedZone("EDT", -4*3600))
	if key := rules.UsageKey("u", eastern); key != "phone_call_usage:u:2026-04" {
		t.Fatalf("the month is UTC's, got %s", key)
	}
	if got := rules.ResetEpoch(eastern); got != time.Date(2026, 5, 1, 0, 0, 0, 0, time.UTC).Unix() {
		t.Fatalf("reset = %d", got)
	}
	quota := rules.NewQuota(rules.ProfileFree, rules.Limits{MonthlyCalls: new(int64(2))}, 1, december)
	if quota.Paid || quota.Used != 1 || *quota.MonthlyLimit != 2 || quota.ResetAt != rules.ResetEpoch(december) {
		t.Fatalf("quota = %+v", quota)
	}
	if len(rules.Profiles()) != 2 || rules.CallReservationKey("CA1") != "phone_call_twiml:CA1" {
		t.Fatal("two profiles; the call key is named for the call")
	}
}
