package rules

func screenRequired() []string {
	return append([]string{
		"operation_id", "schema_version", "pipeline", "gate_outcome", "audit_sample", "extractor", "outcome",
		"error_class", "fallback_reason", "feature_enabled_at_start", "client_bypass",
	}, ListScreenCounters()...)
}

// screenCounterMax is the upper bound of each screen counter, in SCREEN_COUNTERS order.
func screenCounterMax(name string) int64 {
	switch name {
	case "eligible_frames":
		return 1
	case "invalid_items":
		return 8
	default:
		return 1_000_000
	}
}

func normalizeScreen(a map[string]any, c *check) fields {
	c.requireKeys(a, screenRequired(), ListScreenDurations())
	if c.fail == nil && !numberEquals(a["schema_version"], 2) {
		c.fail = invalid("screen_task schema_version must be 2")
	}
	pipeline := bucket(a["pipeline"], InScreenPipelines, nil)
	gate := bucket(a["gate_outcome"], InScreenGateOutcomes, nil)
	extractor := bucket(a["extractor"], InScreenExtractors, nil)
	outcome := bucket(a["outcome"], InScreenOutcomes, nil)
	errorClass := bucket(a["error_class"], InScreenErrorClasses, nil)
	fallbackReason := bucket(a["fallback_reason"], InScreenFallbackReasons, nil)
	counters := make(map[string]int64, len(ListScreenCounters()))
	for _, name := range ListScreenCounters() {
		counters[name] = c.integer(a[name], name, 0, screenCounterMax(name))
	}
	audit := c.boolean(a["audit_sample"], "audit_sample")
	enabled := c.boolean(a["feature_enabled_at_start"], "feature_enabled_at_start")
	bypass := c.boolean(a["client_bypass"], "client_bypass")
	durations := map[string]int64{}
	for _, name := range ListScreenDurations() {
		if value, present := c.optionalDuration(a, name); present {
			durations[name] = value
		}
	}
	stored := map[string]any{
		"operation_id":             c.uuid(a["operation_id"], "operation_id"),
		"schema_version":           int64(2),
		"pipeline":                 pipeline,
		"gate_outcome":             gate,
		"audit_sample":             audit,
		"extractor":                extractor,
		"outcome":                  outcome,
		"error_class":              errorClass,
		"fallback_reason":          fallbackReason,
		"feature_enabled_at_start": enabled,
		"client_bypass":            bypass,
	}
	for name, value := range counters {
		stored[name] = value
	}
	for name, value := range durations {
		stored[name] = value
	}
	return fields{
		attributes: stored,
		counters:   counters,
		dimensions: dimensions(
			dim("pipeline", pipeline), dim("gate_outcome", gate), dimBool("audit_sample", audit),
			dim("extractor", extractor), dim("outcome", outcome), dim("error_class", errorClass),
			dim("fallback_reason", fallbackReason), dimBool("feature_enabled_at_start", enabled),
			dimBool("client_bypass", bypass),
		),
		durations: durations,
	}
}

// voiceOutcome is _voice_outcome: a provided outcome wins; otherwise the reason decides.
func voiceOutcome(reason, provided string) string {
	switch {
	case provided != "":
		return provided
	case reason == "success":
		return "success"
	case InVoiceExcludedReasons(reason):
		return "excluded"
	case reason == "unknown":
		return "unknown"
	default:
		return "failure"
	}
}

func normalizeVoice(a map[string]any, c *check) fields {
	c.requireKeys(a, []string{"operation_id", "phase", "population", "route", "intent"},
		[]string{"outcome", "reason", "latency_ms"})
	phase := c.enum(a["phase"], InVoicePhases, "phase")
	population := c.enum(a["population"], InVoicePopulations, "population")
	intent := c.enum(a["intent"], InVoiceIntents, "intent")
	route := bucket(a["route"], InVoiceRoutes, nil)
	terminal := phase == "terminal"
	// A started turn with no reason has none; a terminal turn always has one.
	reason, hasReason := "", false
	if value, present := a["reason"]; present {
		reason, hasReason = bucket(value, InVoiceReasons, nil), true
	} else if terminal {
		reason, hasReason = "unknown", true
	}
	provided := ""
	if value, present := a["outcome"]; present {
		provided = c.enum(value, InVoiceOutcomes, "outcome")
	}
	outcome := provided
	if terminal {
		outcome = voiceOutcome(orUnknown(reason), provided)
	} else if outcome == "" {
		outcome = "unknown"
	}
	latency, hasLatency := c.optionalDuration(a, "latency_ms")
	stored := map[string]any{
		"operation_id": c.uuid(a["operation_id"], "operation_id"),
		"phase":        phase,
		"population":   population,
		"route":        route,
		"intent":       intent,
		"outcome":      outcome,
	}
	reasonPair := dimensionPair{name: "reason", skip: true}
	if hasReason {
		stored["reason"] = reason
		reasonPair = dim("reason", reason)
	}
	if hasLatency {
		stored["latency_ms"] = latency
	}
	// Only a successful terminal turn contributes its latency to the histogram and the mean.
	durations := map[string]int64{}
	if terminal && outcome == "success" && hasLatency {
		durations["latency_ms"] = latency
	}
	_, counted := durations["latency_ms"]
	healthEvent := "voice_turn_terminal"
	if phase == "started" {
		healthEvent = "voice_turn_started"
	}
	return fields{
		attributes: stored,
		dimensions: dimensions(
			dim("phase", phase), dim("population", population), dim("route", route), dim("intent", intent),
			dim("outcome", outcome), reasonPair,
		),
		durations: durations,
		voice: &Voice{
			HealthEvent: healthEvent, Outcome: outcome, Reason: orUnknown(reason), Route: route, Intent: intent,
			Population: population, DurationMs: durations["latency_ms"], LatencyPresent: counted,
		},
	}
}

func orUnknown(text string) string {
	if text == "" {
		return "unknown"
	}
	return text
}
