package registry

func gb05() Rule {
	return proposed("GB-05", "chain-integrity-by-construction", InternalDivergence, []Cap{OmitInternal},
		[]string{"B17", "B18"}, []string{"backend/utils/batch_pipeline/projection_repair.py:17"},
		"Fresh chains use a unique owner sequence, predecessor links and an owner row lock.",
		[]Match{{Boundary: "projection_hold", Side: PythonOnly, Reason: "chain_repair"}},
		gapFreeChain, ReplayAndShadow, "gb05-fresh-owner-chain-append-race")
}
