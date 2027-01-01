# Use the account sync default for rollover replays

A verified mobile retry could be rejected solely because the account document
omitted the cloud sync setting. The settings read and ordinary admission
already default the absent field to enabled. Rollover now shares the same
account field lookup. A null or false value still refuses replay, and the
settings response returns a boolean for null.

An absent account still fails the transaction. The original recording, later
recording and committed job bindings still require their own explicit true.
The existing engine, deletion, generation, closure, file and packet checks
still apply to the same owner on both routes. No setting is written. No
change to the packet cohort, QA selectors, Go intake or partial recovery.

Compare completed replays and authority refusals on each route after the
serving revision changes. A 202 alone does not verify local file retirement
or a visible Home card. Revert this patch to restore the stricter account
check without changing stored records.
