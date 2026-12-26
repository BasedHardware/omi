# Go-only GPU worker

The [scheduler switch](../batch-pipeline.md#dormant-batch-pull-protocol) leaves
production unchanged. Before disabling Python scheduling, Release must stop
Python intake and verify that the ready queue is empty. Check fresh
`omi_batch_pipeline_admissible_ready_units` samples for fresh, recent and deep
priorities in the current namespace and worker release. Missing samples are
unknown. This gauge excludes parked work and disappears in Go-only mode.
Drain outstanding Python leases and account for delayed retries before the
last local scheduler stops.

A rolling restart retains the existing stop, drain and token-fenced refund
protocol. Unset the switch and restart to resume local pulls and expired-lease
recovery. Go authorization, result persistence and probes remain in place.
Older non-session Go artifacts still require per-item privacy checks.
