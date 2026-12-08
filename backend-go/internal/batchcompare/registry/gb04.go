package registry

func gb04() Rule {
	return proposed("GB-04", "projection-continuation-transactional", InternalDivergence, []Cap{OmitInternal},
		[]string{"B18", "B19", "B20", "B21"}, []string{"backend/database/batch_pipeline_projection_outbox.py:46"},
		"The project lane commits a receipt with the conversation write and atomically enqueues its continuation.",
		[]Match{
			{Boundary: "projection_hold", Side: PythonOnly, Reason: "outbox_rearm"},
			{Boundary: "projection_hold", Side: PythonOnly, Reason: "projection_discovery"},
			{Boundary: "projection_hold", Side: PythonOnly, Reason: "projection_repair"},
			{Boundary: "projection_assign", Path: "/issued/outbox", Side: PythonOnly},
			{Boundary: "projection_assign", Path: "/duration/due_delay_s", Side: PythonOnly},
		}, singleProjection, ReplayAndShadow, "gb04-outbox-crash-after-claim")
}
