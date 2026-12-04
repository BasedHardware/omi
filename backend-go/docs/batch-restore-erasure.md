# Restore Go batch and replay erasures

Keep automated backups and PITR for seven days under D5. After any restore,
keep admission, queue workers and GPU object writers closed through replay
and verification. Keep the restored database isolated from serving. Python
fallback proceeds under ramp revision 2 and stays responsible for its own
Firestore batch purge.

## Restore procedure

1. Restore the desired Postgres snapshot or PITR point to an isolated
   database. Record the exact restored instant and stop any writers that
   can address the affected Go object prefixes.
2. Export the independent, authorized erasure journal through the cutover
   instant with its source high-water mark. Include account wipe grants,
   conversation tombstones, protection intents and accepted owner
   cancellations. Cover the restore instant and include older incomplete
   intents. Use the authoritative export and verify its interval and
   completeness with the source. Keep the file access restricted.
3. Run the following with the isolated DSN and the configured batch bucket
   and namespace. Supply the syncing bucket for pinned syncing artifacts.

   ```sh
   batcherasereplay --database "$RESTORED_DATABASE" \
     --bucket "$BATCH_BUCKET" --namespace "$BATCH_NAMESPACE" \
     --sync-bucket "$SYNC_BUCKET" < "$ERASURE_JOURNAL"
   ```

   The command reads `BATCH_RESTORE_DATABASE_URL` and verifies the target
   database name and migration checksums. It reapplies the validated export
   in journal order. Replay can be repeated after a partial failure.
4. Compare the replayed scope counts, account and key tombstones, and
   protection generation floors against the journal. For an erased account,
   verify zero tenant rows in the queue and every batch table, and an empty
   Go owner object prefix. A conversation may retain ordering edges.
   Protection keeps its owner and can admit the newer generation. Reopen
   admission only when the checks pass and Release approves the restore.

An export is one JSON object with `version: 1`, RFC3339 `restored_at`,
`covered_from`, `covered_to` timestamps, and `entries` in ascending
`authorized_at` order. Each entry carries `tenant`, `scope`,
`engine_epoch`, `generation`, and the applicable `conversation_id` or
`job_id`. Account entries use epoch and generation zero. Export
`covered_from` must precede the restore instant and include any older
pending intents. Limit each file to 16 MiB. The producer and release owner
establish completeness. The command validates the stated interval and every
entry before running any deletes.

Live erasure reads the existing Firestore authority. The restore command
consumes the independent journal and updates Postgres generation floors and
scope fences. Console or restore edits to privacy authority go through
`batch_pipeline_privacy_global/epoch`. A Go transaction that writes
`generation`, `blocked` or `purging` must rotate the 32-hex-character
`memo_token` and set `memo_schema` to 1 in the same transaction.

## Review gates

- Platform supplies the live fence that waits for affected local guards
  and atomically prevents new claims, renewals, settles and continuations
  while retaining queue rows until object cleanup is verified. Persist the
  database fence time and largest GPU lease at the same boundary. On a
  retry, reuse that deadline.
- PA-6 installs the account callback after verifying the wipe grant and
  before queue cascade or acknowledgement. It maps pending drains and
  partial object cleanup to retryable responses. K12 registers the scoped
  workerd route with the workload identity and durable journal writer.
  Enable the account barrier before the first served owner.
- Verify the K5 live fence and replay use the same scope membership and
  generation rules. Prove protection across retained engine epochs,
  conversation source and alias dependencies, and detached-only
  owner cancellation. Provide the authoritative journal exporter and prove
  all GPU writer paths obey the prefix layout and upper write deadline.
- Platform, panel and Luna erasure review cover the deletion merge class.
  The hermetic checks are listed in the [batch objects README](../internal/adapters/batchobjects/README.md).
