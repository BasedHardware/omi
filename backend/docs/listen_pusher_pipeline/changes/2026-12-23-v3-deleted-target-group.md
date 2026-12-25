# Let independent recordings pass a deleted target

The [builder switch](../conversations-v3.md#day-pagination-and-reconcile-reads) accepts one QA owner's full lowercase SHA-256 UID digest and defaults empty. It requires the existing head, size and bounded pending switches. The `v3-budget-groups` cohort independently controls overlapping source and derived budget groups. Membership grants no deleted-target permission. No deployment changes.

A new window blocked by one tombstone can have several sources. Five blocked attempts spanning at least 75 minutes must name the same target, sources and revisions. Only completed, stable, unclaimed pending seeds qualify, and nothing else may lie close enough to become part of the deleted conversation: the builder joins recordings across its silence gap plus a ten minute reconnect gap, so any other recording within that time keeps the owner parked, as unclear evidence or a full list does. The bounded peer scan covers the combined time window. The lease transaction rechecks up to 32 pending revisions, the tombstone and the absent target.

Only the builder lease changes. The next pass may seed unrelated work. A load pulling a held member back in stops before planning. The group stays pending for retry, with its tombstone untouched. The hold expires after 24 hours: the owner then parks again until five more attempts over 75 minutes renew it. Turning the switch off stops skipping these sources immediately.

Not covered, as before this change: a deleted conversation whose recordings another recording follows within that time, words uploaded a second time under another recording, and a recording whose start moved after the deletion. While the hold is in place these stay off Home; after it lapses or the switch goes off, a changed start can plan the words under an id that was never deleted.

Before enabling, drain older builder revisions. Use the same key on every builder and sweep worker. Check the synthetic deleted-group tests, independent commits and unchanged source and tombstone counts. Monitor existing target_deleted set-aside and blocked counters.
