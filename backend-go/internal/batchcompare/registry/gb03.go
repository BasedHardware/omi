package registry

func gb03() Rule {
	return proposed("GB-03", "work-discovery-by-transaction", InternalDivergence, []Cap{OmitInternal},
		[]string{"B17", "B20"}, []string{"backend/utils/batch_pipeline/pump.py:301", "backend/utils/batch_pipeline/serving.py:505"},
		"The completing transaction creates its successor, and the queue persists head waits.",
		[]Match{
			{Boundary: "recovery", Side: PythonOnly, Reason: "ready_scan"},
			{Boundary: "recovery", Side: PythonOnly, Reason: "merge_scan"},
			{Boundary: "recovery", Side: PythonOnly, Reason: "parked_sweep"},
		}, durableChain, ReplayOnly, "gb03-kill-each-successor-boundary")
}
