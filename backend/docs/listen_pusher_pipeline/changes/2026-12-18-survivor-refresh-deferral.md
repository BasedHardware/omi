# Defer enrichment when a survivor refresh loses persistence

During the [sync settle window](../sync-and-recovery.md#sync-full-processing-settle-window-occasion-architecture-step-1),
an append or deletion can fence processing. Enrichment now defers the outbox row for
the existing live retry interval. Replay checks deletion and redirects before refreshing
the latest revision. Direct merge retries and vector fences are unchanged.

SCA-9777 ships with the Python worker, without a flag. See
`test_survivor_lost_persistence_defers_until_current_snapshot` in `tests/unit/test_enrichment_route.py`.
