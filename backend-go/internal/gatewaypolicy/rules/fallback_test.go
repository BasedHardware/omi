package rules

import (
	"slices"
	"testing"
)

func TestFailureClassesListsEveryConstant(t *testing.T) {
	const declared = 13
	classes := FailureClasses()
	if len(classes) != declared {
		t.Fatalf("FailureClasses lists %d classes, the type declares %d", len(classes), declared)
	}
	seen := make(map[FailureClass]bool, len(classes))
	for _, class := range classes {
		if seen[class] {
			t.Errorf("%s is listed twice", class)
		}
		seen[class] = true
		if parsed, ok := ParseFailureClass(string(class)); !ok || parsed != class {
			t.Errorf("%s does not parse back to itself", class)
		}
	}
}

func TestParseFailureClassRefusesUnknown(t *testing.T) {
	for _, name := range []string{"", "timeout", "TIMEOUT_BEFORE_OUTPUT", "provider_500", " invalid_config"} {
		if class, ok := ParseFailureClass(name); ok {
			t.Errorf("ParseFailureClass(%q) = %q, want refused", name, class)
		}
	}
}

// Once output has reached the caller no failure of any class moves the request to another
// provider or route, whatever else is true of the attempt.
func TestNoFallbackAfterOutput(t *testing.T) {
	c := testConfig()
	for _, laneID := range []string{chatLane, desktopLane} {
		lane := c.Lanes[laneID]
		route := c.Routes[lane.ActiveRoute]
		resolved := Resolved{Lane: lane, Active: route, LastKnownGood: c.Routes[lkgID]}
		for _, class := range FailureClasses() {
			for _, last := range []bool{false, true} {
				for _, streaming := range []bool{false, true} {
					attempt := Attempt{Phase: AfterOutput, Class: class, Failed: route.Primary, Last: last, Streaming: streaming}
					if step := NextStep(c.PT, resolved, route, attempt); step != StepFail {
						t.Errorf("%s %s last=%v streaming=%v after output: step %d, want StepFail", laneID, class, last, streaming, step)
					}
				}
			}
		}
	}
}

func TestNextStep(t *testing.T) {
	c := testConfig()
	chat := testResolved()
	desktop := Resolved{Lane: c.Lanes[desktopLane], Active: c.Routes[desktopID], LastKnownGood: c.Routes[desktopID]}
	dream := Resolved{Lane: c.Lanes[dreamLane], Active: c.Routes[dreamID], LastKnownGood: c.Routes[dreamID]}
	cases := []struct {
		name     string
		resolved Resolved
		route    Route
		attempt  Attempt
		want     Step
	}{
		{
			"a timeout on the primary moves to the route's next provider",
			chat, chat.Active, Attempt{Class: TimeoutBeforeOutput, Failed: chat.Active.Primary}, StepNextProvider,
		},
		{
			"a timeout on the route's last provider moves to the last-known-good route",
			chat, chat.Active, Attempt{Class: TimeoutBeforeOutput, Failed: luna(), Last: true}, StepLKG,
		},
		{
			"a failure on the last-known-good route is returned",
			chat, chat.LastKnownGood, Attempt{Class: TimeoutBeforeOutput, Failed: luna(), Last: true, OnLKG: true}, StepFail,
		},
		{
			"a streaming request changes provider but never route",
			chat, chat.Active, Attempt{Class: Provider5xxOmiPaid, Failed: luna(), Last: true, Streaming: true}, StepFail,
		},
		{
			"a streaming request still moves to the next provider",
			chat, chat.Active, Attempt{Class: Provider5xxOmiPaid, Failed: chat.Active.Primary, Streaming: true}, StepNextProvider,
		},
		{
			"a request with an attempt cap never moves on",
			chat, chat.Active, Attempt{Class: TimeoutBeforeOutput, Failed: chat.Active.Primary, Capped: true}, StepFail,
		},
		{
			"a payment failure is not in the route's fallback list and is returned",
			chat, chat.Active, Attempt{Class: Provider402OmiPaid, Failed: chat.Active.Primary}, StepFail,
		},
		{
			"a rejected request is returned, not retried elsewhere",
			chat, chat.Active, Attempt{Class: ProviderInvalidRequest, Failed: chat.Active.Primary}, StepFail,
		},
		{
			"the caller's own key failing is returned",
			chat, chat.Active, Attempt{Class: BYOKAuth, Failed: chat.Active.Primary}, StepFail,
		},
		{
			"reserved Gemini rejecting a request moves to Luna",
			desktop, desktop.Active, Attempt{Class: ProviderInvalidRequest, Failed: desktop.Active.Primary}, StepNextProvider,
		},
		{
			"reserved capacity being unavailable moves to Luna",
			desktop, desktop.Active, Attempt{Class: ReservedCapacityUnavailable, Failed: desktop.Active.Primary}, StepNextProvider,
		},
		{
			"Luna rejecting the request after Gemini did is returned",
			desktop, desktop.Active, Attempt{Class: ProviderInvalidRequest, Failed: luna(), Last: true}, StepFail,
		},
		{
			"Dream never falls back",
			dream, dream.Active, Attempt{Class: ReservedCapacityUnavailable, Failed: dream.Active.Primary, Last: true}, StepFail,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			tc.attempt.Phase = BeforeOutput
			if got := NextStep(c.PT, tc.resolved, tc.route, tc.attempt); got != tc.want {
				t.Errorf("NextStep = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestSelectLKGNeedsADifferentArtifact(t *testing.T) {
	resolved := testResolved()
	if route, ok := SelectLKG(resolved, TimeoutBeforeOutput); !ok || route.ID != lkgID {
		t.Errorf("SelectLKG = %q, %v; want the last-known-good route", route.ID, ok)
	}
	resolved.LastKnownGood = resolved.Active
	if _, ok := SelectLKG(resolved, TimeoutBeforeOutput); ok {
		t.Error("the active route was offered as its own last-known-good")
	}
}

// A class that describes the request, the configuration or the caller's key never crosses
// routes, even when a route artifact lists it in fallback_on.
func TestRouteCannotOptIntoCrossingForNeverClasses(t *testing.T) {
	resolved := testResolved()
	resolved.Active.Fallback = FallbackPolicy{FallbackOn: FailureClasses()}
	for _, class := range FailureClasses() {
		want := !slices.Contains(append(neverClasses(), ProviderInvalidRequest), class)
		if got := LKGEligible(resolved.Lane, resolved.Active, class); got != want {
			t.Errorf("LKGEligible(%s) = %v, want %v", class, got, want)
		}
	}
}

func TestMaxAttempts(t *testing.T) {
	c := testConfig()
	chat, dream := c.Lanes[chatLane], c.Lanes[dreamLane]
	route := c.Routes[activeID]
	cases := []struct {
		name                 string
		lane                 Lane
		limit, allowed, made int
		want                 int
	}{
		{"the route's retry limit applies when there is no cap", chat, 3, 0, 0, 3},
		{"a route limit below one still allows one attempt", chat, 0, 0, 0, 1},
		{"a cap leaves only what earlier attempts did not use", chat, 3, 2, 1, 1},
		{"a spent cap allows no attempt", chat, 3, 1, 1, 0},
		{"an overspent cap allows no attempt", chat, 3, 1, 2, 0},
		{"Dream is asked once whatever the route says", dream, 3, 0, 0, 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			route.MaxAttempts = tc.limit
			if got := MaxAttempts(tc.lane, route, tc.allowed, tc.made); got != tc.want {
				t.Errorf("MaxAttempts = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestAttemptCap(t *testing.T) {
	c := testConfig()
	single := c.Lanes[chatLane]
	single.Traits.SingleAttempt = true
	cases := []struct {
		name           string
		lane           Lane
		flex, budgeted bool
		caller, want   int
	}{
		{"no cap by default", c.Lanes[chatLane], false, false, 0, 0},
		{"the caller's cap is kept", c.Lanes[chatLane], false, false, 3, 3},
		{"a negative caller cap is no cap", c.Lanes[chatLane], false, false, -1, 0},
		{"single-dispatch Flex is one attempt", c.Lanes[chatLane], true, false, 3, 1},
		{"a budgeted proactivity attempt is one attempt", c.Lanes[chatLane], false, true, 0, 1},
		{"a single-attempt lane is one attempt", single, false, false, 5, 1},
		{"Dream is one attempt", c.Lanes[dreamLane], false, false, 5, 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := AttemptCap(tc.lane, tc.flex, tc.budgeted, tc.caller); got != tc.want {
				t.Errorf("AttemptCap = %d, want %d", got, tc.want)
			}
		})
	}
}

func TestActualFallback(t *testing.T) {
	claude := ProviderRef{Provider: anthropic, Model: "claude-haiku-5-5"}
	cases := []struct {
		name       string
		crossRoute bool
		failed     []ProviderRef
		succeeded  ProviderRef
		want       bool
	}{
		{"a first-try success is not a fallback", false, nil, luna(), false},
		{"the same provider and model succeeding on retry is not a fallback", false, []ProviderRef{luna(), luna()}, luna(), false},
		{"another provider succeeding after a failure is a fallback", false, []ProviderRef{claude}, luna(), true},
		{"a success on another route is always a fallback", true, nil, luna(), true},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := ActualFallback(tc.crossRoute, tc.failed, tc.succeeded); got != tc.want {
				t.Errorf("ActualFallback = %v, want %v", got, tc.want)
			}
		})
	}
}

// The loader refuses a class in both lists, so no vector can show which list wins. If such
// a route were ever built, never_fallback_on wins.
func TestNeverListWinsOverFallbackList(t *testing.T) {
	resolved := testResolved()
	resolved.Active.Fallback.NeverFallbackOn = append(neverClasses(), TimeoutBeforeOutput)
	if LKGEligible(resolved.Lane, resolved.Active, TimeoutBeforeOutput) {
		t.Error("a class in never_fallback_on was eligible because fallback_on lists it too")
	}
	if !LKGEligible(resolved.Lane, resolved.Active, Provider5xxOmiPaid) {
		t.Error("a class only in fallback_on was not eligible")
	}
}

// A provider-rejected request moves to Luna only when every condition holds. Each case
// breaks exactly one.
func TestLunaExceptionNeedsEveryCondition(t *testing.T) {
	c := testConfig()
	lane := c.Lanes[desktopLane]
	base := c.Routes[desktopID]
	if !CanTryNextProvider(c.PT, lane, base, base.Primary, ProviderInvalidRequest) {
		t.Fatal("the reserved Gemini route does not move a rejected request to Luna")
	}
	without := func(classes []FailureClass) []FailureClass {
		return slices.DeleteFunc(slices.Clone(classes), func(class FailureClass) bool { return class == ProviderInvalidRequest })
	}
	cases := []struct {
		name   string
		change func(r *Route)
		failed ProviderRef
	}{
		{"the caller's own key paid", func(r *Route) { r.Credential.Mode = BYOK }, base.Primary},
		{"the provider that failed is the fallback", func(*Route) {}, luna()},
		{"the provider that failed is another Gemini model", func(*Route) {}, ProviderRef{Provider: gemini, Model: newFlash}},
		{"the primary is not Gemini", func(r *Route) { r.Primary.Provider = anthropic }, ProviderRef{Provider: anthropic, Model: oldFlash}},
		{"the route may use pay-as-you-go capacity", func(r *Route) { r.ReservedCapacityOnly = false }, base.Primary},
		{"the route has a second fallback", func(r *Route) { r.Fallbacks = append(r.Fallbacks, luna()) }, base.Primary},
		{"the fallback is not Luna", func(r *Route) { r.Fallbacks = []ProviderRef{{Provider: openAI, Model: "gpt-5-nano"}} }, base.Primary},
		{"the route does not list the class", func(r *Route) { r.Fallback.FallbackOn = without(r.Fallback.FallbackOn) }, base.Primary},
		{"the route forbids the class", func(r *Route) {
			r.Fallback.NeverFallbackOn = append(r.Fallback.NeverFallbackOn, ProviderInvalidRequest)
		}, base.Primary},
		{"the credential policy does not list the class", func(r *Route) { r.Credential.FallbackEligible = without(r.Credential.FallbackEligible) }, base.Primary},
		{"the credential policy forbids the class", func(r *Route) {
			r.Credential.NeverFallback = append(r.Credential.NeverFallback, ProviderInvalidRequest)
		}, base.Primary},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			route := c.Routes[desktopID]
			route.Fallbacks = slices.Clone(route.Fallbacks)
			tc.change(&route)
			if CanTryNextProvider(c.PT, lane, route, tc.failed, ProviderInvalidRequest) {
				t.Error("a rejected request was moved to the next provider")
			}
		})
	}
}

// A capped request stops whether or not it streams. Python's streaming path instead moves
// on and then reports "provider attempt budget exhausted" in place of the provider's
// failure (routers/openai_compatible.py); see GP-9 in the DESIGN note.
func TestCappedStreamReportsItsOwnFailure(t *testing.T) {
	c := testConfig()
	chat := testResolved()
	attempt := Attempt{Phase: BeforeOutput, Class: TimeoutBeforeOutput, Failed: chat.Active.Primary, Capped: true, Streaming: true}
	if step := NextStep(c.PT, chat, chat.Active, attempt); step != StepFail {
		t.Errorf("step %d, want StepFail", step)
	}
}
