package rules

import (
	"maps"
	"slices"
	"strings"
)

// ReservationState is what is known about one reserved-capacity order.
type ReservationState string

// The reservation states.
const (
	StateActive   ReservationState = "active"
	StateInactive ReservationState = "inactive"
	StateUnknown  ReservationState = "unknown"
)

// ParseReservationState turns a wire name into a reservation state.
func ParseReservationState(name string) (ReservationState, bool) {
	return parseOne(name, []ReservationState{StateActive, StateInactive, StateUnknown})
}

// StateOverride is an operator's instruction for one order's state.
type StateOverride string

// The overrides. Auto means "follow observation even when a pin says otherwise".
const (
	OverrideActive   StateOverride = "active"
	OverrideInactive StateOverride = "inactive"
	OverrideUnknown  StateOverride = "unknown"
	OverrideAuto     StateOverride = "auto"
)

// ParseStateOverride turns a wire name into a state override.
func ParseStateOverride(name string) (StateOverride, bool) {
	return parseOne(name, []StateOverride{OverrideActive, OverrideInactive, OverrideUnknown, OverrideAuto})
}

// States maps a reservation model to its state. A model that is absent is unknown.
type States map[string]ReservationState

func (s States) of(model string) ReservationState {
	if state, ok := s[model]; ok {
		return state
	}
	return StateUnknown
}

// Capacity is the kind of Vertex capacity an attempt asks for.
type Capacity string

// The capacities.
const (
	// CapacityDedicated is prepaid, reserved throughput.
	CapacityDedicated Capacity = "dedicated"
	// CapacityShared is pay-as-you-go.
	CapacityShared Capacity = "shared"
)

// ParseCapacity turns a wire name into a capacity.
func ParseCapacity(name string) (Capacity, bool) {
	return parseOne(name, []Capacity{CapacityDedicated, CapacityShared})
}

// Traffic types Vertex reports for a served request.
const (
	trafficProvisioned = "PROVISIONED_THROUGHPUT"
	trafficOnDemand    = "ON_DEMAND"
)

// EffectiveStates applies the operator's switches to the observed states. A pin makes the
// pinned model active and every other order inactive; a per-model override then replaces
// that model's state, and "auto" gives it back to observation.
func EffectiveStates(pt PTPolicy, sw Switches, observed States) States {
	states := make(States, len(pt.ReservationModels))
	pinned := slices.Contains(pt.PinModels, sw.PTPin)
	for _, model := range pt.ReservationModels {
		states[model] = observed.of(model)
		if pinned {
			states[model] = StateInactive
			if model == sw.PTPin {
				states[model] = StateActive
			}
		}
	}
	for model, override := range sw.PTOverrides {
		switch override {
		case OverrideAuto:
			states[model] = observed.of(model)
		case OverrideActive:
			states[model] = StateActive
		case OverrideInactive:
			states[model] = StateInactive
		case OverrideUnknown:
			states[model] = StateUnknown
		}
	}
	return states
}

// CutoverStates keeps the operator's switches from reversing what was observed about the
// move of the order. Once the old order is observed inactive it stays inactive, and a pin
// alone cannot make the target look inactive. A live moved order stays exclusive: an
// old-model pin cannot invent evidence that the old order is still there.
func CutoverStates(pt PTPolicy, sw Switches, observed, effective States) States {
	states := maps.Clone(effective)
	if states == nil {
		states = States{}
	}
	current, target := observed[pt.CurrentModel], observed[pt.TargetModel]
	switch {
	case current == StateInactive:
		states[pt.CurrentModel] = StateInactive
		if override, explicit := sw.PTOverrides[pt.TargetModel]; !explicit || override == OverrideAuto {
			states[pt.TargetModel] = observed.of(pt.TargetModel)
		}
	case target == StateActive && current != StateActive:
		states[pt.CurrentModel] = observed.of(pt.CurrentModel)
		states[pt.TargetModel] = StateActive
	}
	return states
}

// PTAction is what a company-paid Gemini request does: Kind and the model that serves it.
type PTAction struct {
	Kind  PTActionKind
	Model string
}

// ManagedAction decides where a company-paid request for anchor goes. It never chooses
// pay-as-you-go Gemini.
//
// An anchor that is not a declared desktop anchor goes to Luna. The retiring model stays on
// its dedicated order while that order is active, or unknown with no live target order.
// Otherwise the product lane's declared destination applies: refuse, or Luna. valid is
// false when the operator pin names a model with no declared order.
func ManagedAction(pt PTPolicy, anchor string, states States, pin, lane string) (action PTAction, valid bool) {
	luna := PTAction{Kind: PTLuna, Model: pt.LunaModel}
	if _, declared := pt.Anchors[pyTrim(anchor)]; !declared {
		return luna, true
	}
	if pin != "" && !slices.Contains(pt.ReservationModels, pyTrim(pin)) {
		return PTAction{}, false
	}
	current, target := states.of(pt.CurrentModel), states.of(pt.TargetModel)
	if current == StateActive || (current == StateUnknown && target != StateActive) {
		return PTAction{Kind: PTDedicated, Model: pt.CurrentModel}, true
	}
	destination, known := pt.InactiveDestinations[lane]
	if !known {
		destination = pt.InactiveDestinations[pt.DefaultInactiveLane]
	}
	if destination == PTRefuse {
		return PTAction{Kind: PTRefuse}, true
	}
	return luna, true
}

// PlannedAttempt is the one Vertex attempt a request may make.
type PlannedAttempt struct {
	Model    string
	Capacity Capacity
}

// PlanFacts are the request facts the attempt plan reads.
type PlanFacts struct {
	// Anchor is the model the route names.
	Anchor string
	// Dream is the request's Dream capacity mode; DreamNone for every other lane.
	Dream DreamMode
	// ProductLane is the product policy lane ("desktop_other", "macos_tasks", ...).
	ProductLane string
	// Observed is the request's snapshot of observed reservation states.
	Observed States
}

// AttemptPlan is the Vertex attempt for a request, or the failure that stops it.
//
// Dream serves only the Dream model: dedicated when reserved, shared when on demand.
// Every other request follows ManagedAction on the cutover states: dedicated serves, a
// refusal is a capability mismatch, and Luna is reported as reserved capacity being
// unavailable so that the route's own fallback takes the request there.
func AttemptPlan(pt PTPolicy, sw Switches, f PlanFacts) (plan PlannedAttempt, failure FailureClass, ok bool) {
	switch f.Dream {
	case DreamReserved, DreamOnDemand:
		if f.Anchor != pt.DreamModel {
			return PlannedAttempt{}, InvalidConfig, false
		}
		capacity := CapacityDedicated
		if f.Dream == DreamOnDemand {
			capacity = CapacityShared
		}
		return PlannedAttempt{Model: pt.DreamModel, Capacity: capacity}, "", true
	case DreamNone:
	}
	states := CutoverStates(pt, sw, f.Observed, EffectiveStates(pt, sw, f.Observed))
	action, valid := ManagedAction(pt, f.Anchor, states, sw.PTPin, f.ProductLane)
	if !valid {
		return PlannedAttempt{}, InvalidConfig, false
	}
	switch action.Kind {
	case PTDedicated, PTRemap:
		return PlannedAttempt{Model: action.Model, Capacity: CapacityDedicated}, "", true
	case PTRefuse:
		return PlannedAttempt{}, CapabilityMismatch, false
	case PTLuna, PTShared:
	}
	return PlannedAttempt{}, ReservedCapacityUnavailable, false
}

// GuardManagedCutover reports whether a dispatch must be blocked because the reserved
// order has moved. It runs when a request is planned and again at dispatch, so a stale
// plan cannot consume the moved order. Once the old order is inactive, or the target order
// is live, no request other than Dream may reach a Gemini flash model; the one exception
// is the retiring model while its own order is still observed active. dream is true for a
// Dream request. The states are the observed ones: a pin cannot undo them.
func GuardManagedCutover(pt PTPolicy, model string, dream bool, observed States) bool {
	if dream || !strings.HasPrefix(model, "gemini-") || !strings.Contains(model, "flash") {
		return false
	}
	current, target := observed[pt.CurrentModel], observed[pt.TargetModel]
	return current == StateInactive ||
		(target == StateActive && (model != pt.CurrentModel || current != StateActive))
}

// HoldRetiringStream reports whether a stream from the retiring model must be held back
// until its traffic type is known, because its order may already have moved.
func HoldRetiringStream(pt PTPolicy, model string, dream bool, observed States) bool {
	return model == pt.CurrentModel && !dream &&
		(observed[pt.TargetModel] == StateActive || observed[pt.CurrentModel] != StateActive)
}

// RejectsOnDemand reports whether a response from the retiring model must be refused
// because Vertex served it from pay-as-you-go capacity. topLevel and nested are the
// traffic types reported at the top of the response and inside its usage.
func RejectsOnDemand(pt PTPolicy, model string, dream bool, topLevel, nested string) bool {
	return model == pt.CurrentModel && !dream && (topLevel == trafficOnDemand || nested == trafficOnDemand)
}

const (
	statusBadRequest      = 400
	statusUnauthorized    = 401
	statusForbidden       = 403
	statusNotFound        = 404
	statusRequestTimeout  = 408
	statusTooManyRequests = 429
	statusServerError     = 500
	statusOK              = 200
	statusMultipleChoices = 300
)

func namesReservedCapacity(text string) bool {
	return strings.Contains(text, "provisioned throughput") || strings.Contains(text, "dedicated")
}

// CapacityExhausted reports whether a response carries the signature Vertex uses for a
// reserved order that is full or absent. An ordinary rate limit does not: treating one as
// overflow would turn backpressure into extra spend.
func CapacityExhausted(status int, message string) bool {
	return status == statusTooManyRequests && namesReservedCapacity(strings.ToLower(message))
}

// ModelUnavailable reports whether the model does not exist at the endpoint the request
// used, so every identically routed request fails.
func ModelUnavailable(status int, message string) bool {
	return status == statusNotFound && strings.Contains(strings.ToLower(message), "publisher model")
}

// CapacityAbsent reports whether a dedicated request failed because no order exists for
// the model.
func CapacityAbsent(status int, message string) bool {
	switch status {
	case statusBadRequest, statusForbidden, statusNotFound, statusTooManyRequests:
	default:
		return false
	}
	text := strings.ToLower(message)
	if !namesReservedCapacity(text) {
		return false
	}
	for _, token := range []string{"not found", "no provisioned", "does not exist", "not configured"} {
		if strings.Contains(text, token) {
			return true
		}
	}
	return false
}

func capacitySignature(status int, message string) bool {
	return CapacityExhausted(status, message) || CapacityAbsent(status, message) || ModelUnavailable(status, message)
}

// ReservedCapacityFailed reports whether a failed Vertex attempt means reserved capacity
// is unavailable, which is the one failure a reserved route answers from Luna. Only a
// dedicated attempt can: for Dream any 429, otherwise a capacity or model-unavailable
// signature.
func ReservedCapacityFailed(status int, message string, capacity Capacity, dream bool) bool {
	if capacity != CapacityDedicated {
		return false
	}
	if dream {
		return status == statusTooManyRequests
	}
	return capacitySignature(status, message)
}

// ClassifyVertexRejection names the failure class of a 4xx Vertex response. ok is false
// for any other status.
func ClassifyVertexRejection(status int, message string, capacity Capacity) (class FailureClass, ok bool) {
	if status < statusBadRequest || status >= statusServerError {
		return "", false
	}
	switch {
	case capacity == CapacityDedicated && capacitySignature(status, message):
		return ReservedCapacityUnavailable, true
	case status == statusUnauthorized || status == statusForbidden:
		return InvalidConfig, true
	case status == statusRequestTimeout:
		return TimeoutBeforeOutput, true
	case status == statusTooManyRequests:
		return Provider429OmiPaid, true
	}
	return ProviderInvalidRequest, true
}

// ObserveAttempt returns the observed states after one Vertex attempt. Only a successful
// dedicated call that Vertex reports as served from provisioned throughput teaches
// anything: it proves the model's order is active. An error is never proof of absence.
func ObserveAttempt(pt PTPolicy, observed States, attempt PlannedAttempt, status int, trafficType string) States {
	if !slices.Contains(pt.ReservationModels, attempt.Model) || attempt.Capacity != CapacityDedicated ||
		status < statusOK || status >= statusMultipleChoices || trafficType != trafficProvisioned {
		return observed
	}
	next := maps.Clone(observed)
	if next == nil {
		next = States{}
	}
	next[attempt.Model] = StateActive
	return next
}
