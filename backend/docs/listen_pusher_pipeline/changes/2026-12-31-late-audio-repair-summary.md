# Direct summary tasks for repaired late uploads

The [late audio repair](../../../scripts/repair_go_late_audio_dead_letters.py) now hands pending quiet
cards to the v3 summary worker after each successful commit and readback. The sweep can be paused and
skips old uploads. Its schedule, age limit and flags are unchanged. No new flag is required.

Before applying, deploy the quiet readers. Configure the existing Cloud Tasks binding with
`SYNC_TASKS_PROJECT`, `SYNC_TASKS_LOCATION`, `SYNC_TASKS_INVOKER_SA` and `SYNC_TASKS_OIDC_AUDIENCE`.
The HTTPS target comes from `CONVERSATIONS_V3_TASKS_URL`. The sync handler URL
(`SYNC_TASKS_HANDLER_URL`) supplies the default target origin and audience. The operator must be able
to read and enqueue on both running queues under `CONVERSATIONS_V3_TASKS_QUEUE` (default
`conversations-v3`). First summaries use `-summary` and rewrites use `-memory`. Neither uses the user
End queue. Quiet processing preserves existing tasks and suppresses notifications, apps and webhooks.

A Firestore commit can succeed before task creation fails. Check the created, deduped and failed
summary task counts. If interrupted or stopped on enqueue failure, fix the binding or queue first.
A normal rerun skips repaired recordings. Run the same script with `--resume LOG` using the original
private write log to inspect pending work, then add `--stop-file PATH --apply` to retry. Resume checks
the current card revision, repaired fields and privacy fences, skips settled cards and writes no
Firestore fields. Named tasks deduplicate repeated creates. Verify that pending clears and notes settle
before continuing the batch. Keep the log private.

See the [repair tests](../../../tests/unit/test_repair_go_late_audio_dead_letters.py) and
[summary route tests](../../../tests/unit/test_conversations_v3_stage_queues.py).
