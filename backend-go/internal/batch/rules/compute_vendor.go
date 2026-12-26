package rules

import (
	"errors"
	"slices"
)

// VendorService identifies a callable batch vendor, independent of the GPU route.
type VendorService string

// Callable vendors on the batch surface.
const (
	VendorModulate VendorService = "modulate"
	VendorSoniox   VendorService = "soniox"
)

func validVendorService(service VendorService) bool {
	return service == VendorModulate || service == VendorSoniox
}

// VendorAttemptOutcome is the closed disposition of one vendor attempt
// (utils/observability/reasons.py:722–739).
type VendorAttemptOutcome string

// Vendor attempt outcomes recorded by the provider shell.
const (
	VendorRunning         VendorAttemptOutcome = "running"
	VendorOK              VendorAttemptOutcome = "ok"
	VendorSilence         VendorAttemptOutcome = "silence"
	VendorError5xx        VendorAttemptOutcome = "error_5xx"
	VendorTimeout         VendorAttemptOutcome = "timeout"
	VendorRateLimited     VendorAttemptOutcome = "rate_limited"
	VendorCreditRefusal   VendorAttemptOutcome = "credit_refusal"
	VendorEmptyValidated  VendorAttemptOutcome = "empty_validated"
	VendorInvalidResponse VendorAttemptOutcome = "invalid_response"
	VendorAbandoned       VendorAttemptOutcome = "abandoned"
	VendorSuperseded      VendorAttemptOutcome = "superseded"
	VendorLocalFailure    VendorAttemptOutcome = "local_failure"
)

// VendorAttempt is a validated, operation-fenced fact from the attempt ledger.
// An ambiguous paid outcome always holds. A transport error or invalid reply
// without an authoritative settled failure also holds by default.
type VendorAttempt struct {
	Number           int
	Service          VendorService
	Outcome          VendorAttemptOutcome
	AudioSeconds     float64
	Ambiguous        bool
	FailureConfirmed bool
}

const (
	maxVendorAttempts      = 4
	maxBillableVendorCalls = 2
)

// NextVendorAttempt returns the record number to reserve, or zero when refused.
// A trailing unbilled refusal can be replaced at the record cap. Validate the
// history before considering replacement, and recheck under the reservation CAS.
// vendor_route_contracts.py:354–378,406–410,465–487, provider_stt.py:175–193.
// Per reconciled-plan.md D1, abandoned and otherwise ambiguous attempts block
// failover even when Python would allow it (provider_stt.py:1445–1476).
func NextVendorAttempt(attempts []VendorAttempt, service VendorService) int {
	if !validVendorService(service) || len(attempts) > maxVendorAttempts {
		return 0
	}
	billable := 0
	for i, attempt := range attempts {
		if attempt.Number != i+1 || !validVendorService(attempt.Service) ||
			!allowsVendorFailover(attempt) {
			return 0
		}
		if VendorAttemptBillable(attempt) {
			if attempt.Service == service {
				return 0
			}
			billable++
		}
	}
	if billable >= maxBillableVendorCalls {
		return 0
	}
	if len(attempts) == maxVendorAttempts {
		if unbilledVendorRefusal(attempts[len(attempts)-1].Outcome) {
			return len(attempts)
		}
		return 0
	}
	return len(attempts) + 1
}

func allowsVendorFailover(attempt VendorAttempt) bool {
	if attempt.Ambiguous {
		return false
	}
	switch attempt.Outcome {
	case VendorRateLimited, VendorCreditRefusal, VendorEmptyValidated:
		return true
	case VendorError5xx, VendorTimeout, VendorInvalidResponse:
		return attempt.FailureConfirmed
	case VendorRunning, VendorOK, VendorSilence, VendorAbandoned, VendorSuperseded, VendorLocalFailure:
		return false
	default:
		return false
	}
}

func unbilledVendorRefusal(outcome VendorAttemptOutcome) bool {
	return outcome == VendorRateLimited || outcome == VendorCreditRefusal
}

// VendorAttemptBillable charges even a silence answer if audio was sent.
// vendor_route_contracts.py:354–365,406–410.
func VendorAttemptBillable(attempt VendorAttempt) bool {
	if attempt.Outcome == VendorSilence {
		return attempt.AudioSeconds > 0
	}
	return !unbilledVendorRefusal(attempt.Outcome)
}

// VendorCandidates keeps the admitted primary first and adds unique, callable
// table candidates only when failover is enabled and armed. provider_stt.py:1286–1296.
func VendorCandidates(primary VendorService, table []VendorService, failoverArmed bool) []VendorService {
	var candidates []VendorService
	if validVendorService(primary) {
		candidates = append(candidates, primary)
	}
	if failoverArmed {
		for _, service := range table {
			if validVendorService(service) && !slices.Contains(candidates, service) {
				candidates = append(candidates, service)
			}
		}
	}
	return candidates
}

// VendorSkipsSpeech is the local short-speech rule for a validated strict VAD
// inspection. A missing measurement never authorizes silence.
// provider_stt.py:586–621,1152–1176.
func VendorSkipsSpeech(measured *float64, minimum float64) bool {
	return measured != nil && *measured >= 0 && *measured <= maxVADAudioSeconds &&
		(*measured == 0 || *measured < minimum)
}

// PaidAttemptAction tells the shell how it may use an operation reservation.
type PaidAttemptAction string

// Actions permitted by the durable paid reservation or receipt.
const (
	PaidSubmit  PaidAttemptAction = "submit"
	PaidRecover PaidAttemptAction = "recover"
	PaidUse     PaidAttemptAction = "use_result"
	PaidHold    PaidAttemptAction = "hold"
)

// DecidePaidAttempt interprets an operation ledger observation. Pass a receipt
// only after checking its operation and validating it. A new reservation may
// submit once. An existing reservation may only recover by the same operation.
// A completed lookup with no valid result never permits another submission.
// provider_stt.py:1421–1476 and reconciled-plan.md D1 (ambiguous paid holds).
func DecidePaidAttempt(newReservation, reserved, recoveryChecked, hasValidResult bool) PaidAttemptAction {
	if hasValidResult {
		return PaidUse
	}
	if !reserved {
		return PaidHold
	}
	if newReservation && !recoveryChecked {
		return PaidSubmit
	}
	if recoveryChecked {
		return PaidHold
	}
	return PaidRecover
}

// VendorAvailability is the live slot and health observation. Slot precedes
// health. A full service neither spends its budget nor counts as unhealthy.
type VendorAvailability struct {
	Service  VendorService
	SlotFree bool
	Healthy  bool
}

// VendorWorkAction identifies the next action for a pending provider unit.
type VendorWorkAction string

// Actions after evaluating vendor eligibility and availability.
const (
	VendorStart VendorWorkAction = "start"
	VendorWait  VendorWorkAction = "wait_slot"
	VendorPark  VendorWorkAction = "vendor_held"
	VendorHold  VendorWorkAction = "failed_held"
)

// VendorWorkDecision supplies a service/record to reserve, a service to wait
// on, or the unhealthy services whose recovery can wake the vendor hold.
type VendorWorkDecision struct {
	Action     VendorWorkAction
	Service    VendorService
	Attempt    int
	WaitingFor []VendorService
}

// DecideVendorWork applies provider_stt.py:1108–1122,1142–1166,1298–1349.
// Observations are in VendorCandidates order. Only include current, explicitly
// checked candidates; never obtain a slot, probe or budget from within this rule.
func DecideVendorWork(attempts []VendorAttempt, candidates []VendorAvailability) VendorWorkDecision {
	var full VendorService
	var refused []VendorService
	for _, candidate := range candidates {
		number := NextVendorAttempt(attempts, candidate.Service)
		if number == 0 {
			continue
		}
		if !candidate.SlotFree {
			if full == "" {
				full = candidate.Service
			}
			continue
		}
		if candidate.Healthy {
			return VendorWorkDecision{Action: VendorStart, Service: candidate.Service, Attempt: number}
		}
		refused = append(refused, candidate.Service)
	}
	if full != "" {
		return VendorWorkDecision{Action: VendorWait, Service: full}
	}
	if len(refused) > 0 {
		return VendorWorkDecision{Action: VendorPark, WaitingFor: refused}
	}
	return VendorWorkDecision{Action: VendorHold}
}

// VendorSlotRetryDelay expects a random fraction in [0,1) supplied by the shell.
// provider_stt.py:1373–1377.
func VendorSlotRetryDelay(fraction float64) (float64, error) {
	if !(fraction >= 0 && fraction < 1) {
		return 0, errors.New("invalid vendor slot jitter")
	}
	return 5 * (1 + fraction), nil
}
