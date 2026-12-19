# Batch privacy retention

`retention.json` declares completion-only `expires_at` policies for jobs, result
logs, artifact references, intake mappings and projection receipts in both stage namespaces.
`scripts/batch_pipeline_ttl.py --project PROJECT` prints the exact plan offline.
The lead's authorized operator uses the same command with `--apply` and records
the returned ACTIVE states before any cohort rollout. This uses Firestore Admin
`updateMask=ttl_config`; it preserves existing single-field indexes. The central
index manifest intentionally rejects `ttl=true`, so TTL has a separate manifest.
No policy has been applied by this change.

`account-privacy-receipt-retention.json` separately declares a 90-day replay
window for the derived `account_operations` receipts. Preview it with
`scripts/batch_pipeline_ttl.py --project PROJECT --policy deploy/batch-pipeline/account-privacy-receipt-retention.json`.
The policy applies to `expires_at` on receipts. The owner row and durable epoch
head keep their existing lifetime.

`language-decision-retention.json` separately declares the seven-day TTL on
`language_decisions`, the content-free sticky multilingual LID decision per
conversation that sync intake reuses instead of probing again. Preview it with
`scripts/batch_pipeline_ttl.py --project PROJECT --policy deploy/batch-pipeline/language-decision-retention.json`.
Readers ignore an expired row, so the policy only reclaims storage.

`provider-attempt-retention.json` separately declares the 30-day TTL on
content-free provider attempt-evidence rows used by the eligibility-to-start
sample. Preview it with
`scripts/batch_pipeline_ttl.py --project PROJECT --policy deploy/batch-pipeline/provider-attempt-retention.json`.
Release must apply and confirm the target stage's index and TTL before
deploying the evidence writer; see
[`provider-stt-eligibility-wait.md`](../../docs/runbooks/provider-stt-eligibility-wait.md)
for rollout and rollback.

`pushd-app-integration-retention.json` declares 24-hour expiry for the durable
pushd request-owner epochs. Preview it with
`scripts/batch_pipeline_ttl.py --project PROJECT --policy deploy/batch-pipeline/pushd-app-integration-retention.json`.
The pushd app-integration route remains gated until the owner confirms the TTL
field is ACTIVE in the customer data plane.

Encrypted staged audio/result objects are erased 24 hours after successful
projection. `expire_completed_segment` arms cleanup only once the projection is
ready; the maintenance pump drains `cleanup_completed_artifacts`, which deletes
the object and then its artifact receipt (SCA-8001), at the pace rule
`batch_cleanup_pace` sets (40 rows a second unless the rule says otherwise; 0
stops it). A receipt a queued or dead-lettered late privacy sweep may still
match stays as the 45-day receipt instead, so that sweep can still find it and
erase the owner's Postgres copy: unless the sweep queue's owner ids, read after
the receipt's reservation window closed, lack its owner. Jobs, results and intakes keep a 45-day TTL, matching content-ledger
replay retention. Unprojected results, queued work and dead letters have no
expiry: retain accepted audio until successful completion or erasure. See
`backend/docs/listen_pusher_pipeline/changes/2026-12-10-batch-cleanup-deletes-receipts.md`.

Deletion persists intent first and erases all stage namespaces even with admission
off. A pre-upload artifact reference remains in the erasure outbox until its
2-minute in-flight IO window closes; the maintenance sweep erases it again and
removes the reference. Failed storage cleanup retains retry state. Hash-only
privacy generations and deletion authorities have no TTL, so a stale result cannot
reopen an account. The shared-live GPU reservation path is retired, so no
reservation outlives a purge.

Conversation erasure keeps only a content-free result ordering edge when a
predecessor has not projected yet. Its state is `erased`, with no result, URI or
source/target identity. `erased_predecessors` verifies these edges back to the
current cursor; projection expires them only after committing its cursor advance.
The erasure transaction advances a directly adjacent cursor itself. Account
erasure removes these receipts too. This keeps unrelated later work resumable
without permitting deleted content to project.
