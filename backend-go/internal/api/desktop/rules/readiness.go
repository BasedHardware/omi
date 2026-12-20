// Package rules maps public desktop probes to their wire contract.
package rules

// ProbeResult is the closed set of Redis readiness observations.
type ProbeResult uint8

// The observations returned by the configured probe or boot config.
const (
	ProbeUnconfigured ProbeResult = iota + 1
	ProbeReady
	ProbeUnexpected
	ProbeCommand
	ProbeTransport
	ProbeAuth
)

// RedisStatus is the Redis part of the public readiness reply.
type RedisStatus struct {
	Status       string `json:"status"`
	FailureClass string `json:"failure_class,omitempty"`
}

// Readiness preserves desktop_core.redis_readiness_response without publishing
// any command, connection or authentication error provided by Redis.
func Readiness(result ProbeResult) RedisStatus {
	switch result {
	case ProbeUnconfigured:
		return RedisStatus{Status: "not_configured", FailureClass: "not_configured"}
	case ProbeReady:
		return RedisStatus{Status: "ready"}
	case ProbeUnexpected:
		return RedisStatus{Status: "unexpected_response", FailureClass: "command_data"}
	case ProbeCommand:
		return RedisStatus{Status: "unavailable", FailureClass: "command_data"}
	case ProbeAuth:
		return RedisStatus{Status: "unavailable", FailureClass: "auth_config"}
	case ProbeTransport:
		return RedisStatus{Status: "unavailable", FailureClass: "transport"}
	}
	return RedisStatus{Status: "unavailable", FailureClass: "transport"}
}
