# Merge source review

The operating team checks these Grafana alerts daily. The Go-batch rules in
[go-batch.json](../../charts/monitoring/alerts/go-batch.json) record a ticket for
`two-lane-lead` when the oldest review exceeds one hour for 15 minutes. Each
uses the Services Telegram receiver with `omi-tier-silent`. The alert is recorded
silently. It wakes nobody. Review owner deletions and unconfirmed results the same day.

| Alert | `why` on `omi_sync_originals_owed_records` | Clock on the private job |
| --- | --- | --- |
| `omi-merge-source-review` | `merge_cleanup` | `merge_cleanup_owed_at` |
| `omi-merge-owner-deleted` | `merge_owner_deleted` | `merge_owner_deleted_at` |
| `omi-merge-result-missing` | `merge_result_missing` | `merge_result_missing_at` |

Use the maximum current nonnegative sample across dispatchers. The first count includes
both subsets. A blank result, NaN or stale sample means the count is unknown. Check
dispatcher health and escalate to the operating team. Use `omi_sync_originals_owed_oldest_seconds`
with the same labels for age. Keep account and conversation identifiers out of alerts.

## Review a job

Under authorized access, read `conversation_finalization_jobs` ordered by the relevant
clock. Require `status=cleanup_owed` and `phase=source_cleanup`. Record the lease epoch,
attempt count, `cleanup_reason`, `cleanup_result` and document version privately. Check
account deletion, legal holds, outstanding workers, source bindings, transfer receipts,
audio generations, recording claims and other conversations listing each source. Preserve
the job, source rows, files and corrections throughout review. Leave previously closed jobs alone.

| Destination | Evidence required before closure |
| --- | --- |
| Live | Verify the owner's completed result, all words, edits and playable audio. Resolve the recorded refusal and verify every source's custody and remaining work. |
| Merged onward | Follow owner-scoped rows, marks and sealed jobs to the final live result. Apply the live checks there. Leave ambiguous or moving chains pending. |
| `merging` | A destination is in another merge. Keep the review open and follow that job to its outcome. |
| `uncertain` | The destination is unconfirmed. Check for a locked or unfinished result, conflicting links, an incomplete chain or an earlier rolled-back merge of the result. Keep the review open. |
| Owner deletion | Verify the deletion mark and its scope. Keep the job owed, with no automated retry. Require authorization and receipts for any further erasure. |
| Missing | Escalate the same day. Preserve every copy and identify the last proven destination. Require verified custody or an authorized recovery decision before further work. |

An onward merge can read as `missing` after the later job expires (90 days).
Follow `original_merged_into` and `original_steps` in the owner's retained records.
Check the final conversation's merge metadata and contents. Missing links alone
cannot establish deletion.

A worker that stalled before the job became owed may finish parts of source
cleanup after review starts. Recheck the hidden sources once workers stop.
The live result holds the merged words, photos, tasks and audio.

The replay worker checks the destination every six hours until an owner deletion.
It never retries source maintenance on an owed job. There is no supported command
to complete this review. Keep it owed and escalate to the backend owner for a
reviewed repair with lease and version checks. Require evidence for every source,
a durable disposition and a fresh count before closing the ticket. Do not edit the
job directly, replay a merge, or resend a completion notice.
