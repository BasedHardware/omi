# Bound the conversations v3 recovery sweep

SCA-11096 followed 248 gateway timeouts in 380 sweep requests. A stale recording scan
could spend most of the 600 seconds reading entire conversations before the first wake.

The sweep now reads only the pending timestamp and document reference, then wakes each
eligible owner once as pages arrive. After 210 seconds it stops between rows and saves
the cutoff and last timestamp/path in a stage-specific Redis key for one hour. Keeping
the cutoff fixed lets the pass reach its end even as more recordings become stale.
The next pass starts at the oldest pending recording. A lost cursor can repeat wakes.
Only the existing durable markers determine what remains owed.

The [recovery runbook](../../runbooks/conversations-v3.md#recovery-sweep) lists phase limits,
failure signals and rollout checks. No flag, index, scheduler or schema change is needed.
Revert this change to roll back. The cursor expires on its own.
