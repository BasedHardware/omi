package registry

func gb11() Rule {
	return proposed("GB-11", "silence-dropped-at-admission", InternalDivergence, []Cap{OmitInternal, PaidReduction},
		[]string{"B13", "B20"}, []string{"backend/utils/batch_pipeline/contracts.py:189"},
		"Deferred. Go may avoid internal work for silence whose zero-speech proof binds the same audio.",
		[]Match{{Boundary: "admission", Side: GoOnly, Reason: "proven_silence"}},
		provenSilence, ReplayOnly, "gb11-silence-proof-bound-to-audio")
}
