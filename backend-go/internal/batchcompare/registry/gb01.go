package registry

func gb01() Rule {
	return proposed("GB-01", "scheduler-state-not-ported", InternalDivergence, []Cap{OmitInternal},
		[]string{"B03", "B09"}, []string{"backend/utils/batch_pipeline/scheduler.py:80", "backend/database/batch_pipeline_store.py:390"},
		"Queue claims, tenant turns and atomic readiness replace scheduler reseed and repair.",
		[]Match{
			{Boundary: "lease", Side: PythonOnly, Reason: "scheduler_reseed"},
			{Boundary: "lease", Side: PythonOnly, Reason: "scheduler_repair"},
		}, exclusiveFairLeases, ReplayAndShadow, "gb01-mixed-priority-owner-contention")
}
