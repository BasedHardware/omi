package telemetry

import (
	"context"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// fleetRequest is the undecoded beacon. The route spends the caller's rate slot before it
// looks at the body, so the body is checked in the handler, in Python's order, not in the
// decode step.
type fleetRequest struct {
	encoding   string
	body       []byte
	appBuild   string
	appVersion string
}

func decodeFleet(in apix.Input) (fleetRequest, *apix.Error) {
	return fleetRequest{
		encoding: in.Header("Content-Encoding"), body: in.Body,
		appBuild: in.Header("X-App-Build"), appVersion: in.Header("X-App-Version"),
	}, nil
}

// fleetDeny counts a refused beacon and returns its response: the reason as the code.
func (u *unit) fleetDeny(reason rules.FleetReason, status int, header map[string]string) *apix.Error {
	u.ports.Metrics.FleetRejected(reason)
	return &apix.Error{
		Status: status, Reason: fleetRequestReason(reason), Detail: fleetDetail{Code: string(reason)}, Header: header,
	}
}

func fleetRequestReason(reason rules.FleetReason) apix.Reason {
	switch reason {
	case rules.FleetTooLarge:
		return ReasonFleetTooLarge
	case rules.FleetRateLimited:
		return ReasonFleetRateLimited
	case rules.FleetLimiterUnavailable:
		return ReasonFleetLimiterUnavailable
	case rules.FleetInvalidSchema, rules.FleetUnknownEvent, rules.FleetUnknownOutcome, rules.FleetUnknownHistogram,
		rules.FleetInvalidWindow, rules.FleetAbsurdCountReason, rules.FleetBodyTimeout:
		return ReasonFleetRefused
	}
	return ReasonFleetRefused
}

func (u *unit) fleetSummary(ctx context.Context, call apix.Call, req fleetRequest) (fleetReceipt, error) {
	admission, err := u.ports.FleetLimiter.Reserve(ctx, call)
	if err != nil {
		// The sink is optional and fails closed: a limiter outage must not become hot ingest.
		return fleetReceipt{}, u.fleetDeny(rules.FleetLimiterUnavailable, 503, map[string]string{"Retry-After": "60"})
	}
	if !admission.Allowed {
		retry := strconv.Itoa(max(1, admission.RetryAfter))
		return fleetReceipt{}, u.fleetDeny(rules.FleetRateLimited, 429, map[string]string{"Retry-After": retry})
	}
	if encoding := strings.ToLower(strings.TrimSpace(req.encoding)); encoding != "" && encoding != "identity" {
		return fleetReceipt{}, u.fleetDeny(rules.FleetInvalidSchema, 415, nil)
	}
	if len(req.body) > rules.FleetMaxBytes {
		return fleetReceipt{}, u.fleetDeny(rules.FleetTooLarge, 413, nil)
	}
	payload, _, ok := decodeJSON(req.body)
	if !ok {
		return fleetReceipt{}, u.fleetDeny(rules.FleetInvalidSchema, 422, nil)
	}
	summary, reason := rules.ValidateFleetSummary(payload, u.registry, u.schema, u.clock.Now())
	if reason != "" {
		return fleetReceipt{}, u.fleetDeny(reason, 422, nil)
	}
	band := rules.FleetBuildBand(req.appBuild, req.appVersion, u.registry.Backlog.Builds)
	u.ports.Metrics.FleetAccepted(summary, band)
	return fleetReceipt{SchemaVersion: 1, Accepted: true, Clamped: summary.Clamped}, nil
}
