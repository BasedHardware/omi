# Recording and merge custody

Recording release follows the recording’s own claims. It rechecks custody and source listings under
the audio gate. A blocked source can wait while the other prefixes are erased. A release mark identifies that operation independently of a deletion requested by
the owner. Delayed chunk passes keep blocked IDs for another pass.

A manual merge records the destination before cleanup, including when the first original arrives
later. Only named uploads enter the shared rotation at merge time. Each forwarded step retains
its claimant evidence. The lease and the other listings are checked together. Deleting the result schedules the
existing originals runner for its recorded ancestors. The recording pause and rollout controls
are unchanged. See [archive link cleanup](../sync-and-recovery.md#archive-link-cleanup) and
`tests/integration/test_recording_originals_emulator.py`.

After an interruption, both the recording purge and delayed cleanup follow the deletion mark
of a missing intermediate row. A one-day deferral increments
`omi_conversations_v3_audio_purges_total{outcome="blocked"}` once per blocked attempt.

Delayed cleanup checks both source redirects when a row and its mark disagree. A saved
redirect back to the recording stays in its purge review. Link delivery schedules the
usual version check for a merged source named by a later cascade.
Archive review checks both destinations on a source mark, including marks crossed by a row redirect.

After a fifth unsuccessful cleanup attempt, return each remaining source under its original
owner. Clear the job binding and the duplicate markers for that result. Keep transferred edits
on the result so that editing or merging a returned source cannot replay them. Count the
visible copies once. A missing result returns the sources without a completion notice.

The finalization queue rechecks a moving result or interrupted return daily. An owner deletion
stays pending without a retry. Neither path removes source audio. The merge source review
alert checks the oldest pending time, including the wait before a retry. Previously closed
jobs remain closed. See `tests/integration/test_merge_source_review_emulator.py`.
