package registry

func pb01() Rule {
	return proposed("PB-01", "route_split_allowance_hold", PythonBug, []Cap{OmitInternal},
		[]string{"B08"}, []string{"backend/database/batch_pipeline_intake.py:177", "backend/database/batch_pipeline_allowance_hold.py:22"},
		"Go checks owner exhaustion independently of provider routing before choosing a recognizer.",
		[]Match{{Boundary: "allowance_hold", Side: GoOnly, Reason: "route_split_allowance"}},
		fundedRelease, ReplayOnly, "pb01-provider-and-parakeet-grant-replay")
}
