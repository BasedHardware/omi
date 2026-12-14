# Held backlog conversations of paid owners skip the 72 h age gate (rule `held_backlog_summaries`, off)

Held speech can arrive after the 72-hour enrichment cutoff. A legacy conversation
then has a placeholder title and can remain hidden on Home. The default-off
`held_backlog_summaries` pilot permits a first summary for newly created paid
legacy conversations under one shared $20 lifetime budget. A creation receipt,
live plan, eligible source and a committed reservation are required. Retries
consume additional budget. Existing history stays parked.

See [the operating procedure](../../runbooks/enrichment-age-gate.md#held-backlog-summary-pilot-off)
for exact-build evidence, measurement and rollback. Coverage lives in
`tests/unit/test_enrichment_held_backlog.py`.
