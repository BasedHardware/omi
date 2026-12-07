package registry

func gb07() Rule {
	return proposed("GB-07", "erasure-by-lock-not-rescan", InternalDivergence, []Cap{OmitInternal},
		[]string{"B17", "B23"}, []string{"backend/database/batch_pipeline_purge.py:410"},
		"Tenant and job locks fence page-wise erasure while the owner log retains the ordering edge.",
		[]Match{{Boundary: "purge", Side: PythonOnly, Reason: "purge_rescan"}},
		emptyErasureScope, ReplayOnly, "gb07-purge-during-worker-settlement")
}
