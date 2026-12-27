package registry

func gb09() Rule {
	return proposed("GB-09", "retry-backoff-curve", InternalDivergence, []Cap{InternalDuration},
		[]string{"B12"}, []string{"backend/utils/batch_pipeline/retry_policy.py:39"},
		"Fallback if per-kind policy cannot reproduce Python's retry curve.",
		[]Match{{Boundary: "retry", Path: "/duration/retry_delay_s", Side: Both}},
		attemptsAndTerminal, ReplayAndShadow, "gb09-retry-cap-with-equal-attempts")
}
