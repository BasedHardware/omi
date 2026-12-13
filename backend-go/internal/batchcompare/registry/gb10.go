package registry

func gb10() Rule {
	return proposed("GB-10", "server-side-unit-sizing", InternalDivergence, []Cap{Regrain},
		[]string{"B03", "B27"}, []string{"backend/utils/batch_pipeline/intake.py:1105"},
		"Deferred. Go owns unit sizing, with per-upload coverage and exact strict parity required.",
		[]Match{{Boundary: "admission", Side: GoOnly, Reason: "unit_sizing"}},
		uploadCoverage, ReplayOnly, "gb10-server-sizing-with-boundary-word")
}
