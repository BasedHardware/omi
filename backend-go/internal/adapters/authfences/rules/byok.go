// Package rules decides which enrolled BYOK providers a request may use.
package rules

import (
	"maps"
	"slices"
	"time"
)

const heartbeatTTL = 7 * 24 * time.Hour

// Mode controls whether a fingerprint failure refuses the request.
type Mode uint8

// Route modes.
const (
	Validate Mode = iota
	Recovery
)

// Refusal describes a failed check on an enrolled provider.
type Refusal uint8

// Possible enrolment checks.
const (
	None Refusal = iota
	Missing
	Mismatch
)

// Fingerprint is a stored enrolment digest, distinct from a provider name or request key.
type Fingerprint string

// State is the tenant's decoded enrolment, independent of any request.
type State struct {
	Active       bool
	LastSeen     time.Time
	HasLastSeen  bool
	Fingerprints map[string]Fingerprint
	Malformed    bool
}

// Input contains the facts the fence collected for this request.
type Input struct {
	Present []string
	Mode    Mode
	State   State
	Now     time.Time
	Verify  func(provider string, storedFP Fingerprint) bool
}

// Result carries sorted provider names or the first failed check.
type Result struct {
	Keys     []string
	Refuse   Refusal
	Provider string
}

// Decide collapses inactive or malformed enrolments to no capabilities.
func Decide(in Input) Result {
	s := in.State
	if len(in.Present) == 0 || s.Malformed || !s.Active || !s.HasLastSeen || in.Now.Sub(s.LastSeen) > heartbeatTTL {
		return Result{}
	}

	var result Result
	for _, provider := range slices.Sorted(maps.Keys(s.Fingerprints)) {
		if !slices.Contains(in.Present, provider) {
			return refuse(in.Mode, Missing, provider)
		}
		if !in.Verify(provider, s.Fingerprints[provider]) {
			return refuse(in.Mode, Mismatch, provider)
		}
		result.Keys = append(result.Keys, provider)
	}
	return result
}

func refuse(mode Mode, reason Refusal, provider string) Result {
	if mode == Recovery {
		return Result{}
	}
	return Result{Refuse: reason, Provider: provider}
}
