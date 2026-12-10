package rules

import (
	"encoding/json"
	"strconv"
)

// numberOf is the numeric value Python compares with ==: a JSON number, or a bool as 0/1.
func numberOf(value any) (float64, bool) {
	switch v := value.(type) {
	case json.Number:
		parsed, err := strconv.ParseFloat(v.String(), 64)
		return parsed, err == nil
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}

func normalizeUpload(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"attempt_id", "phase", "source"},
		[]string{"http_status", "failure_class", "latency_ms", "operation_id"})
	phase := c.enum(a["phase"], InUploadPhases, "phase")
	source := c.enum(a["source"], InUploadSources, "source")
	stored := map[string]any{"phase": phase, "source": source}
	failure := dimensionPair{name: "failure_class", skip: true}
	if value, present := a["failure_class"]; present {
		failure = dim("failure_class", c.enum(value, InFailureClasses, "failure_class"))
		stored["failure_class"] = failure.value
	}
	if value, present := a["http_status"]; present {
		stored["http_status"] = c.integer(value, "http_status", 100, 599)
	}
	latency, hasLatency := c.optionalDuration(a, "latency_ms")
	if hasLatency {
		stored["latency_ms"] = latency
	}
	if value, present := a["operation_id"]; present {
		stored["operation_id"] = c.uuid(value, "operation_id")
	}
	stored["attempt_id"] = c.uuid(a["attempt_id"], "attempt_id")
	return fields{
		attributes: stored,
		dimensions: dimensions(dim("phase", phase), dim("source", source), failure),
		durations:  latencyDurations(latency, hasLatency),
	}
}

func normalizeConversation(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"operation_id", "outcome"}, []string{"latency_ms", "latency_basis"})
	outcome := c.enum(a["outcome"], InConversationOutcomes, "outcome")
	stored := map[string]any{"outcome": outcome}
	basis := dimensionPair{name: "latency_basis", skip: true}
	if value, present := a["latency_basis"]; present {
		basis = dim("latency_basis", c.enum(value, InLatencyBases, "latency_basis"))
		stored["latency_basis"] = basis.value
	}
	latency, hasLatency := c.optionalDuration(a, "latency_ms")
	if hasLatency {
		stored["latency_ms"] = latency
	}
	stored["operation_id"] = c.uuid(a["operation_id"], "operation_id")
	return fields{
		attributes: stored,
		dimensions: dimensions(dim("outcome", outcome), basis),
		durations:  latencyDurations(latency, hasLatency),
	}
}

func normalizeIngress(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{
		"operation_id", "phase", "reason", "subscription_confirmed", "recovery_outcome", "recovery_spent",
		"reconnect_spent",
	}, []string{"unverified_duration_ms"})
	phase := bucket(a["phase"], InIngressPhases, ResolveIngressPhaseAliases)
	reason := bucket(a["reason"], InIngressReasons, nil)
	recovery := bucket(a["recovery_outcome"], InRecoveryOutcomes, nil)
	confirmed := c.boolean(a["subscription_confirmed"], "subscription_confirmed")
	recoverySpent := c.boolean(a["recovery_spent"], "recovery_spent")
	reconnectSpent := c.boolean(a["reconnect_spent"], "reconnect_spent")
	unverified, hasUnverified := c.optionalDuration(a, "unverified_duration_ms")
	stored := map[string]any{
		"operation_id":           c.uuid(a["operation_id"], "operation_id"),
		"phase":                  phase,
		"reason":                 reason,
		"subscription_confirmed": confirmed,
		"recovery_outcome":       recovery,
		"recovery_spent":         recoverySpent,
		"reconnect_spent":        reconnectSpent,
	}
	durations := map[string]int64{}
	if hasUnverified {
		stored["unverified_duration_ms"] = unverified
		durations["unverified_duration_ms"] = unverified
	}
	return fields{
		attributes: stored,
		dimensions: dimensions(
			dim("phase", phase), dim("reason", reason), dimBool("subscription_confirmed", confirmed),
			dim("recovery_outcome", recovery), dimBool("recovery_spent", recoverySpent),
			dimBool("reconnect_spent", reconnectSpent),
		),
		durations: durations,
	}
}

func normalizeWedge(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"operation_id", "phase", "trigger", "outcome"}, []string{"latency_ms"})
	phase := c.enum(a["phase"], InWedgePhases, "phase")
	trigger := bucket(a["trigger"], InWedgeTriggers, ResolveWedgeTriggerAliases)
	outcome := bucket(a["outcome"], InWedgeOutcomes, nil)
	latency, hasLatency := c.optionalDuration(a, "latency_ms")
	stored := map[string]any{
		"operation_id": c.uuid(a["operation_id"], "operation_id"),
		"phase":        phase,
		"trigger":      trigger,
		"outcome":      outcome,
	}
	if hasLatency {
		stored["latency_ms"] = latency
	}
	return fields{
		attributes: stored,
		dimensions: dimensions(dim("phase", phase), dim("trigger", trigger), dim("outcome", outcome)),
		durations:  latencyDurations(latency, hasLatency),
	}
}

func normalizeDevice(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"operation_id", "vendor", "disconnect_class", "recovery_outcome", "duration_ms"},
		[]string{"hci_reason_code", "intentional"})
	vendor := bucket(a["vendor"], InDeviceVendors, nil)
	disconnect := bucket(a["disconnect_class"], InDisconnectClasses, nil)
	recovery := bucket(a["recovery_outcome"], InRecoveryOutcomes, nil)
	sessionMs := c.integer(a["duration_ms"], "duration_ms", 0, SessionDurationMaxMs)
	stored := map[string]any{
		"vendor": vendor, "disconnect_class": disconnect, "recovery_outcome": recovery, "duration_ms": sessionMs,
	}
	intentional := dimensionPair{name: "intentional", skip: true}
	if value, present := a["intentional"]; present {
		flag := c.boolean(value, "intentional")
		intentional = dimBool("intentional", flag)
		stored["intentional"] = flag
	}
	if value, present := a["hci_reason_code"]; present {
		stored["hci_reason_code"] = c.integer(value, "hci_reason_code", 0, 255)
	}
	stored["operation_id"] = c.uuid(a["operation_id"], "operation_id")
	return fields{
		attributes: stored,
		dimensions: dimensions(
			dim("vendor", vendor), dim("disconnect_class", disconnect), dim("recovery_outcome", recovery), intentional,
		),
		durations: map[string]int64{"duration_ms": sessionMs},
	}
}

// normalizeDeviceSignal validates the event and its optional flags before the key check,
// as _device_signal does, and keeps the client's attributes as the stored form.
func normalizeDeviceSignal(a map[string]any, c *check) fields {
	event := c.enum(a["event"], InDeviceSignalEvents, "event")
	dims := map[string]string{"event": event}
	var optional []string
	switch event {
	case "local_wal_stuck":
		optional = []string{"over_age", "over_count"}
		for _, key := range optional {
			if value, present := a[key]; present {
				dims[key] = strconv.FormatBool(c.boolean(value, key))
			}
		}
	case "capture_wedge_detected":
		optional = []string{"block_reason"}
		var reason any = "missing"
		if value, present := a["block_reason"]; present {
			reason = value
		}
		dims["block_reason"] = c.enum(reason, InWedgeBlockReasons, "block_reason")
	}
	c.requireKeys(a, []string{"event"}, optional)
	stored := make(map[string]any, len(a)+1)
	for key, value := range a {
		stored[key] = value
	}
	if reason, present := dims["block_reason"]; present {
		stored["block_reason"] = reason
	}
	return fields{attributes: stored, dimensions: dims, durations: map[string]int64{}}
}

func normalizeFallback(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"operation_id", "area", "from", "to", "reason", "outcome"}, []string{"latency_ms"})
	area := "other"
	if text, ok := a["area"].(string); ok && InFallbackAreas(text) {
		area = text
	}
	outcome := c.enum(a["outcome"], InFallbackOutcomes, "outcome")
	origin := bucket(a["from"], InFallbackEndpoints, nil)
	dest := bucket(a["to"], InFallbackEndpoints, nil)
	reason := bucket(a["reason"], InFallbackReasons, nil)
	latency, hasLatency := c.optionalDuration(a, "latency_ms")
	stored := map[string]any{
		"operation_id": c.uuid(a["operation_id"], "operation_id"),
		"area":         area,
		"from":         origin,
		"to":           dest,
		"reason":       reason,
		"outcome":      outcome,
	}
	if hasLatency {
		stored["latency_ms"] = latency
	}
	return fields{
		attributes: stored,
		dimensions: dimensions(
			dim("area", area), dim("from", origin), dim("to", dest), dim("reason", reason), dim("outcome", outcome),
		),
		durations: latencyDurations(latency, hasLatency),
	}
}
