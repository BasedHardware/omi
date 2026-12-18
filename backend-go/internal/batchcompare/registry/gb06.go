package registry

func gb06() Rule {
	return proposed("GB-06", "admission-receipt-bridge", InternalDivergence, []Cap{OmitInternal},
		[]string{"B02", "B03"}, []string{"backend/database/batch_pipeline_intake.py:60"},
		"Go prepares inert rows, pins the Firestore receipt, then activates all siblings atomically.",
		[]Match{
			{Boundary: "admission", Side: GoOnly, Reason: "admission_prepare"},
			{Boundary: "admission", Side: GoOnly, Reason: "admission_pin"},
		}, atomicReadiness, ReplayOnly, "gb06-crash-between-pin-and-activate")
}
