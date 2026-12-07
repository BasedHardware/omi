package registry

func gb02() Rule {
	return proposed("GB-02", "lease-recovery-by-claim", InternalDivergence, []Cap{OmitInternal},
		[]string{"B10", "B12", "B14", "B15"}, []string{"backend/utils/batch_pipeline/scheduler.py:1205",
			"backend/database/batch_pipeline_recovery_discovery.py:1"},
		"The next claim reclaims expired leases using the database clock.",
		[]Match{
			{Boundary: "retry", Side: PythonOnly, Reason: "lease_expiry_sweep"},
			{Boundary: "recovery", Side: PythonOnly, Reason: "recovery_discovery"},
		}, fencedTakeover, ReplayAndShadow, "gb02-expired-lease-with-stale-settlement")
}
