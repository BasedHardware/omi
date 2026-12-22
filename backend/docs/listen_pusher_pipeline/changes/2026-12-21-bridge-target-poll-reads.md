# Pending bridge target reads

Both checks in a pending live bridge poll still read the target independently.
The first can only decline assignment while capture is in progress. The second
checks the current owner, deletion state and whether the target is still open.
For standard inline records these decisions skip photos, transcript decoding,
corrections and title rendering. Processing targets still need the full
conversation for overlap proof. Completed targets still use the Home projection.
Encrypted and offloaded targets retain their usual reader on the same snapshot.

The poll interval, expiry, redirect and claim rules stay unchanged. Either
`SYNC_OPERATION_SNAPSHOT_ENABLED=false` or a zero `backfill_task_reads`
cohort restores the original target reads. Count skipped hydrations by
`operation` on `omi_sync_backfill_metadata_reads_total` using `bridge_open`
and `bridge_wait`. These count checks, including two on a continuing open
target. They do not measure billable reads saved.

The [emulator comparison](../../../scripts/sync_bridge_target_reads_emulator_test.py)
runs a full no-lineage bridge poll. Legacy targets without a photo marker go
from six to four reads. Targets marked as having no photos use four reads on
either path. Neither poll writes. These counts exclude outbox claim and rearm.
