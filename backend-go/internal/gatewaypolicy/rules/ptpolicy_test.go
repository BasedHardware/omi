package rules

import "testing"

func observed(current, target ReservationState) States {
	return States{oldFlash: current, newFlash: target}
}

func TestAttemptPlan(t *testing.T) {
	pt := testPT()
	pinned := DefaultSwitches()
	pinned.PTPin = oldFlash
	cases := []struct {
		name     string
		switches Switches
		facts    PlanFacts
		want     PlannedAttempt
		failure  FailureClass
	}{
		{
			"the retiring model keeps its dedicated order while that order is active",
			DefaultSwitches(), PlanFacts{Anchor: oldFlash, Dream: DreamNone, ProductLane: "desktop_other", Observed: observed(StateActive, StateUnknown)},
			PlannedAttempt{Model: oldFlash, Capacity: CapacityDedicated}, "",
		},
		{
			"nothing observed keeps the retiring model dedicated",
			DefaultSwitches(), PlanFacts{Anchor: oldFlash, Dream: DreamNone, ProductLane: "desktop_other", Observed: States{}},
			PlannedAttempt{Model: oldFlash, Capacity: CapacityDedicated}, "",
		},
		{
			"once the old order is inactive the request is handed to the route's Luna fallback",
			DefaultSwitches(), PlanFacts{Anchor: oldFlash, Dream: DreamNone, ProductLane: "desktop_other", Observed: observed(StateInactive, StateActive)},
			PlannedAttempt{}, ReservedCapacityUnavailable,
		},
		{
			"a lane declared to refuse is refused once the old order is inactive",
			DefaultSwitches(), PlanFacts{Anchor: oldFlash, Dream: DreamNone, ProductLane: "macos_legacy_tasks", Observed: observed(StateInactive, StateActive)},
			PlannedAttempt{}, CapabilityMismatch,
		},
		{
			"an operator pin cannot bring back an order observed inactive",
			pinned, PlanFacts{Anchor: oldFlash, Dream: DreamNone, ProductLane: "desktop_other", Observed: observed(StateInactive, StateUnknown)},
			PlannedAttempt{}, ReservedCapacityUnavailable,
		},
		{
			"a model that is not a desktop anchor goes to Luna",
			DefaultSwitches(), PlanFacts{Anchor: "gemini-9", Dream: DreamNone, ProductLane: "desktop_other", Observed: observed(StateActive, StateActive)},
			PlannedAttempt{}, ReservedCapacityUnavailable,
		},
		{
			"reserved Dream is dedicated on the Dream model",
			DefaultSwitches(), PlanFacts{Anchor: newFlash, Dream: DreamReserved, Observed: observed(StateInactive, StateActive)},
			PlannedAttempt{Model: newFlash, Capacity: CapacityDedicated}, "",
		},
		{
			"on-demand Dream is shared on the Dream model",
			DefaultSwitches(), PlanFacts{Anchor: newFlash, Dream: DreamOnDemand, Observed: States{}},
			PlannedAttempt{Model: newFlash, Capacity: CapacityShared}, "",
		},
		{
			"Dream on any other model is a configuration error",
			DefaultSwitches(), PlanFacts{Anchor: oldFlash, Dream: DreamReserved, Observed: States{}},
			PlannedAttempt{}, InvalidConfig,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			plan, failure, ok := AttemptPlan(pt, tc.switches, tc.facts)
			if plan != tc.want || failure != tc.failure || ok != (tc.failure == "") {
				t.Errorf("AttemptPlan = %+v, %q, %v; want %+v, %q", plan, failure, ok, tc.want, tc.failure)
			}
		})
	}
}

func TestObserveAttempt(t *testing.T) {
	pt := testPT()
	dedicated := PlannedAttempt{Model: newFlash, Capacity: CapacityDedicated}
	cases := []struct {
		name    string
		attempt PlannedAttempt
		status  int
		traffic string
		want    ReservationState
	}{
		{"a dedicated success served from provisioned throughput proves the order is active", dedicated, 200, "PROVISIONED_THROUGHPUT", StateActive},
		{"a success served on demand proves nothing", dedicated, 200, "ON_DEMAND", StateUnknown},
		{"a success with no traffic type proves nothing", dedicated, 200, "", StateUnknown},
		{"an error is never proof of absence", dedicated, 429, "PROVISIONED_THROUGHPUT", StateUnknown},
		{"a shared attempt proves nothing", PlannedAttempt{Model: newFlash, Capacity: CapacityShared}, 200, "PROVISIONED_THROUGHPUT", StateUnknown},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			before := States{newFlash: StateUnknown}
			after := ObserveAttempt(pt, before, tc.attempt, tc.status, tc.traffic)
			if after[newFlash] != tc.want {
				t.Errorf("state after = %q, want %q", after[newFlash], tc.want)
			}
			if before[newFlash] != StateUnknown {
				t.Error("the caller's states were modified")
			}
		})
	}
	other := ObserveAttempt(pt, States{}, PlannedAttempt{Model: "gemini-9", Capacity: CapacityDedicated}, 200, "PROVISIONED_THROUGHPUT")
	if len(other) != 0 {
		t.Errorf("a model with no declared order taught a state: %v", other)
	}
}

func TestRejectsOnDemand(t *testing.T) {
	pt := testPT()
	cases := []struct {
		name        string
		model       string
		dream       bool
		top, nested string
		want        bool
	}{
		{"the retiring model served on demand is refused", oldFlash, false, "ON_DEMAND", "", true},
		{"the traffic type inside usage counts too", oldFlash, false, "", "ON_DEMAND", true},
		{"provisioned traffic is accepted", oldFlash, false, "PROVISIONED_THROUGHPUT", "", false},
		{"another model may be served on demand", newFlash, false, "ON_DEMAND", "", false},
		{"Dream is governed by its own capacity mode", oldFlash, true, "ON_DEMAND", "", false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if got := RejectsOnDemand(pt, tc.model, tc.dream, tc.top, tc.nested); got != tc.want {
				t.Errorf("RejectsOnDemand = %v, want %v", got, tc.want)
			}
		})
	}
}

func TestClosedSetsRefuseUnknownNames(t *testing.T) {
	if _, ok := ParseReservationState("auto"); ok {
		t.Error(`"auto" is an override, not a state`)
	}
	if _, ok := ParseStateOverride("on"); ok {
		t.Error(`"on" is not a state override`)
	}
	if _, ok := ParseCapacity("on_demand"); ok {
		t.Error(`"on_demand" is not a capacity`)
	}
	if _, ok := ParseSurface("openai.responses"); ok {
		t.Error("an unknown surface parsed")
	}
	if _, ok := ParseCacheMode(""); ok {
		t.Error("an empty cache mode parsed")
	}
}
