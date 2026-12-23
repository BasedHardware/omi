# Let independent recordings pass a deleted target

The [builder switch](../conversations-v3.md#day-pagination-and-reconcile-reads) accepts one QA owner's full lowercase SHA-256 UID digest and defaults empty. It requires the existing head, size and bounded pending switches. The `v3-budget-groups` cohort independently controls overlapping source and derived budget groups. Membership grants no deleted-target permission. No deployment changes.

A new window blocked by one tombstone can have several sources. Five blocked attempts spanning at least 75 minutes must name the same target, sources and revisions. Only completed, stable, unclaimed pending seeds with overlapping speech spans qualify. A competing overlap, unclear evidence or a full list keeps the owner parked. The bounded peer scan covers the combined time window. The lease transaction rechecks up to 32 pending revisions, the tombstone and the absent target.

Only the builder lease changes. The next pass may seed unrelated work. A load pulling a held member back in stops before planning. The group stays pending for retry, with its tombstone untouched. The hold expires after 24 hours. Turning the switch off stops skipping these sources immediately.

Before enabling, drain older builder revisions. Use the same key on every builder and sweep worker. Check the synthetic deleted-group tests, independent commits and unchanged source and tombstone counts. Monitor existing target_deleted set-aside and blocked counters.
