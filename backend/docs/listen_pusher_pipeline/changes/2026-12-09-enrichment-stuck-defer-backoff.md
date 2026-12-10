# Progressive backoff for stuck enrichment custody deferrals

An enrichment obligation deferred by a cause that can last for hours (`open_live_target`,
`pending_live_bridge`, `redirect_unresolved`, `conversation_missing`) used to poll at its
caller's 30-120 s cadence for six hours, then hourly until the 72 h age gate. Now each poll
waits a quarter of the current episode's age (`deferred_since`). The wait is capped at one hour
until the episode is a day old and at six hours after that. The caller's requested wake is always
the floor. A new episode still polls at 30-120 s for its first minutes. The extra resume delay is
at most a quarter of the time the row has already waited.

Nothing wakes these rows when the live capture closes or the bridge lands. The poll is the only
way they resume, and the maintenance sweep re-wakes a row only once its `due_at` has passed.
Custody, fences, the episode rule and the age gate are unchanged.

Kill switch: `ENRICHMENT_STUCK_DEFER_PROGRESSIVE_BACKOFF=false` (read on every call) restores the
old schedule. To check the effect, compare
`sum(increase(omi_consumer_results_total{kind="enrichment",outcome="deferred",reason="not_due"}[1h]))`
before and after the release.
