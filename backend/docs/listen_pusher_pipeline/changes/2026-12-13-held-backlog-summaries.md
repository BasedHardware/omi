# Held backlog conversations of paid owners get one bounded summary past the 72 h age gate (rule `held_backlog_summaries`, off)

Held speech can arrive after the 72-hour enrichment cutoff. A legacy conversation
then has a placeholder title and can remain hidden on Home. With
`held_backlog_summaries` on, a newly created paid legacy conversation can get
one first-party, summary-only summary.

Each attempt needs a privacy-fenced claim that rechecks plan and source and
commits a prepaid charge with the lease. Charges are sharded credit under the
`held_summary_credits` campaign ceiling ($20 lifetime including overhead),
at most two per revision, and never refunded. The lease runs
`ProcessingTrigger.HELD_BACKLOG_SUMMARY`. Relevance is assessed and the
historical placeholder short-circuit is bypassed for this trigger only. The run
creates no derived effects, apps, reminders, memories or webhooks. Input and
output are bounded, and there is no agentic, rerouted or retried notes call. The
delivered summary settles like an open-time historical summary (`local_only` is
not stamped). Appends, existing history and v3 recordings are unchanged.

2026-12-14: replaced the exact-build singleton ledger from #28409 with sharded
prepaid credit and the explicit claim grant, so a backend deploy no longer
pauses the experiment.

See [the operating procedure](../../runbooks/enrichment-age-gate.md#held-backlog-summaries-held_backlog_summaries-off).
Coverage lives in `tests/unit/test_enrichment_held_backlog.py`.
