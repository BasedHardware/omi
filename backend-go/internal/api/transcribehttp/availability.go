// Package transcribehttp reports streaming speech recognition availability.
package transcribehttp

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AvailabilityName names the read-only subset that apid mounts in wave 3. The
// presence, profile and sample reads need Cloud Storage and stay unmounted.
const AvailabilityName = "speech-stt-availability"

// AvailabilityDeclaration lists the subset's one route. It does no I/O.
func AvailabilityDeclaration() apix.Unit { return availabilityUnit() }

// AvailabilityUnit serves GET /v3/speech-profile/stt-availability. Python's
// is_stt_available returns True while configured_chain_enabled() does, and that
// function returns True unconditionally (utils/stt/live_rollout.py), so the
// answer is constant and needs no port.
func AvailabilityUnit() (apix.Unit, error) { return availabilityUnit(), nil }

func availabilityUnit() apix.Unit {
	read := apix.FirstPartyReadPolicy(apix.DomainUserProfile, []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, apix.NoRateLimit())
	return apix.Unit{Name: AvailabilityName, Reasons: []apix.Reason{"stt_availability"}, Routes: []apix.Route{
		{Method: "GET", Pattern: "/v3/speech-profile/stt-availability", Policy: read, Handle: apix.NoInputJSON(available)},
	}}
}

func available(context.Context, apix.Call) (map[string]any, error) {
	return map[string]any{"available": true}, nil
}
