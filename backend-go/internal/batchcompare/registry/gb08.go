package registry

func gb08() Rule {
	return proposed("GB-08", "no-contention-or-cache-artifacts", InternalDivergence, []Cap{OmitInternal},
		[]string{"B23", "B25"}, []string{"backend/database/batch_pipeline_store.py:362", "backend/database/batch_privacy_write_cache.py:19"},
		"Go locks rows with bounded retry and reads privacy authority in the write transaction.",
		[]Match{
			{Boundary: "retry", Side: PythonOnly, Reason: "contention_retry"},
			{Boundary: "recovery", Side: PythonOnly, Reason: "privacy_cache"},
		}, stableEffects, ReplayOnly, "gb08-conflict-recomputes-write-set")
}
