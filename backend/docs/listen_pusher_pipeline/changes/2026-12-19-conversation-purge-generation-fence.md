# Fence recreated conversation batch purges

After a purge completes, a new deletion can recreate the job at the same
Firestore path while Cloud Tasks still reserves its old task name. Reusing
generation 1 lets a late delivery claim the new deletion.

[The dispatcher](../../../database/conversation_batch_purge_jobs.py) and
[the worker sealing a scan follower](../../../database/batch_pipeline_conversation_purge_scans.py)
now choose the larger of the stored generation plus one and the job's Firestore
update time in integer microseconds since the Unix epoch. A late queue response
cannot overwrite a newer schedule. Handback preserves an existing cooldown.
Task payloads, checkpoints, segment journals and deletion scope are unchanged.

Keep [owner-scan coalescing](../conversation-lifecycle.md#conversation-deletion-owner-scan-switch)
off (`CONVERSATION_BATCH_PURGE_COALESCING_ENABLED=false`) and reconciler redrive
active. [The fence baseline](https://github.com/BasedHardware/omi/pull/29289)
adds no retry policy or dispatch cap. Before using it to roll back
[the separate retry change](https://github.com/BasedHardware/omi/pull/29260),
Release must retain and qualify the image built from main and replay both
directions.

**Do not roll back to a pre-fence dispatcher.** It can reuse generation 1 even
with coalescing off. Neither consumer can distinguish that stale delivery from
the new one. The [recreation test](../../../tests/integration/test_conversation_purge_redrive_emulator.py)
exercises both consumers and shows why rollback must preserve the fence.
