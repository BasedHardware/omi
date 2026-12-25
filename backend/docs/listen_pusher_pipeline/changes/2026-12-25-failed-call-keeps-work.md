# A failed call keeps the work

A provider or store that does not answer no longer counts as a finished step.

- **Merge.** When notes for the merged conversation cannot be written, the merge stops before it deletes
  the originals. An ordinary merge rolls back at once. A durable one is rolled back by its recovery sweep
  after the ten-minute lease.
- **Live words.** When the open conversation cannot be read, or its row is gone, the drained words and
  photos go back to the front of the queue and are tried again with the existing backoff.
- **Live session.** A failed usage or credit call is logged and tried on the next tick. Billing marks move
  only after a successful write, so the seconds carry over. The last flush can no longer stop finalization.
- **Settled enrichment.** When the memory provider does not answer, tasks and the search vector are still
  written, then the error is raised so the revision is not checkpointed and is tried again. This stops one
  day after the conversation ended, because the outbox has no attempt limit. The eager path is unchanged.
- **Playback.** A stored chunk that could not be read fails the build, which the task retries. A chunk that
  is missing or cannot be decoded is still skipped.

No flags, wire fields or payloads change. Tests are in `tests/unit/`: `test_merge_created_webhook.py`,
`test_live_oversized_persist_recovery.py`, `test_listen_runtime_regressions.py`,
`test_conversations_v3_memory_flex.py` and `test_failed_call_is_not_an_answer.py`.
