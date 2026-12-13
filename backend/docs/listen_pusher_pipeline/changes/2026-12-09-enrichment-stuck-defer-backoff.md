# Progressive backoff for stuck live-custody enrichment deferrals

An enrichment obligation deferred because its live capture is still open (`open_live_target`) or
its bridge has not landed (`pending_live_bridge`) polls at its caller's cadence for six hours:
every 120 s, or every 30 s for the bridge. After six hours it polls hourly until the 72 h age gate.

`ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF` is off by default, and while it is off that schedule is
unchanged. When it is on, each poll of these two causes waits a quarter of the current episode's
age (`deferred_since`). The wait is never longer than the existing hourly ceiling and never earlier
than the caller's requested wake. Because of that floor, a new episode still polls at 30-120 s for
its first minutes. The extra resume delay is at most a quarter of the time the row has already
waited. Past the grace both settings poll hourly, so the 72 h age-gate decision does not change.
`redirect_unresolved` and `conversation_missing` keep the old schedule.

Nothing wakes these rows when the live capture closes or the bridge lands. The poll is the only way
they resume, and the maintenance sweep re-wakes a row only once its `due_at` has passed. Custody,
fences and the episode rule are unchanged.

Activation: each ramp step is a reviewed PR that sets the value in
`backend/deploy/runtime_env/prod.overlay.yaml` (backend-integration first, then backend-sync). A live
env edit on a serving revision does not last: the next omi-deployer roll renders the candidate env
from that manifest and drops anything else.

Rollback: turning the switch off changes only future calculations. A row that is already scheduled
keeps its persisted `due_at`, which is at most one hour out, the same as today's hourly poll, so no
repair is needed. To check the effect, compare
`sum(increase(omi_consumer_results_total{kind="enrichment",outcome="deferred",reason="not_due"}[1h]))`
before and after, alongside the latency guards listed in the PR.
