# Why an upload waits for its recording

`omi_record_jobs_missing_conversation_total{branch}` splits the final
`omi_sync_upload_responses_total{status="503",reason="record_jobs_missing",branch="conversation"}`
on both Python upload routes. Each retry counts again. The two counters share the
upload attribution switch. Compare rates over several scrape intervals.

First match wins in this order.

1. `still_recording` means an active, undrained producer with a live lease.
2. `phone_files_or_review` means a review marker or an empty recording with evidence of phone files or a pending upload window.
3. `protected_edit` means protected content still blocks recovery. A drained producer past its deadline can proceed with an edit.
4. `empty_first_window` means server batch has no confirmed audio window.
5. `active_or_unknown_lease` means the recording session has no verifiable expired lease.
6. `check_retired` means the quiet check finished.
7. `check_disabled_or_missed` means the switch is off, the check is missing or invalid, or its next reconciliation is overdue by the replay grace.
8. `over_24h_unexplained` means server creation was over a day ago with none of those signals.
9. `unclassified` covers younger unexplained waits, partial continuations and incomplete observations.

`not_looked` stands outside this order. A process makes at most two of these reads at
once, because uploads need the same threads. Further answers are counted there without a read.

A background read checks the quiet job and session together. A short provenance
snapshot can require one extra metadata read. The edit check uses only content
already loaded for the upload. No title, notes, transcript or audio is fetched
for this counter. State can advance between the answer and observation.

See [record admission](../record-admission.md).
