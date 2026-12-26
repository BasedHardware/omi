# Firestore migration epoch for delayed batch erasure

Use this when production Firestore moves to a new database, as in SCA-6184 (nam5 `(default)` → `omi-uc1`). That move
uses Google's eventing-migration tool: a Dataflow backfill plus Eventarc live sync keep `omi-uc1` current, then a short
write freeze stops every writer on nam5 and every writer is switched to `omi-uc1`.

## Why

- Every document the tool writes into `omi-uc1` (backfill or live sync) gets a new `create_time` and `update_time`.
- `omi-uc1` has no point-in-time history from before those writes.
- `batch_privacy_late_sweeps` decides receipt erasure from receipt `create_time`, and the scope from history at the
  policy Commit.
- On a copied intent, both inputs are wrong. The intent completes or is superseded with nothing erased, and nothing
  reports the miss.
- `account_deleted` intents do not depend on either input and are not affected.

## Cutover settings

1. `FIRESTORE_MIGRATION_EPOCH` is the freeze, in RFC3339, not a copy or export time.
   - Pick it during the freeze, after the last write to nam5 (the write fence is confirmed) and before any writer is
     switched to `omi-uc1`.
   - Use a whole minute, for example `date -u +%Y-%m-%dT%H:%M:00Z` taken at least 60 s after the last nam5 write.
     Point-in-time reads older than an hour must name a whole minute, and the re-drive reads the source at the epoch.
2. Put it in the same revision env as the database switch (`FIRESTORE_DATABASE_ID=omi-uc1`), on every service that runs
   the `main.py` reconcile loop (`backend`, `backend-integration`).
   - A revision that reads the new database without the epoch can skip erasures silently.
   - Before writers are unfrozen, the Release owner reads the env of each revision that receives traffic on both
     services and confirms the selector and the epoch together.
3. Once now ≥ epoch, the reconciler dead-letters every non-account intent with `changed_at < epoch`:
   - It happens on the first attempt, before any metadata read.
   - The intent gets `dead_letter_error: migration_epoch` and keeps neither `due_at` nor `execute_at`.
   - It increments `omi_batch_pipeline_privacy_post_window_dead_letters_total{error="migration_epoch"}` and logs
     `batch privacy late sweep intent dead-lettered cause=migration_epoch`.
   - Expect `omi-batch-privacy-erasure-dead-letter` and the dead-stock alert to fire. Those intents are owed to the
     re-drive below.
4. Before the epoch is reached, setting it changes nothing. If it is unset, behaviour does not change at all. If the
   value cannot be read, intents retry every 5 minutes and none completes.

## Re-drive (after the flip)

`backend/scripts/redrive_batch_privacy_migration_epoch.py` finishes those intents. It uses the normal sweep: the
account gate, `_authorize`/`_advance`, the generation-pinned object delete and the Postgres purge. All of those run
on the target database. Only three things are read from the source database, which still has them:

- the policy Commit time (the source intent's `create_time`);
- the scope at that Commit;
- each receipt's `create_time`, read at the epoch when TTL has removed the receipt from the source since.

Run it with:

- the backend runtime env: `JOBSTORE_PG_*`, `BUCKET_BATCH_PIPELINE`, `BUCKET_TEMPORAL_SYNC_LOCAL` and
  `FIRESTORE_MIGRATION_EPOCH`;
- for `--apply`, `GCP_AGENT_TIER=prod-operator` and `--epoch` equal to `FIRESTORE_MIGRATION_EPOCH`. There is no
  other stop switch: stop the process to stop the drive;
- an identity that can write `omi-uc1` and read nam5 `(default)`. The nam5 fence denies writes only. If a read fence is
  ever added, add `--source-impersonate` with a service account that can still read nam5.

Run the three steps in this order, right after the flip. `FIRESTORE_MIGRATION_EPOCH` holds the value read back from the
serving revisions.

```bash
cd backend
# 1. Dry run: no writes. It certifies scope from the source and counts what would be erased.
python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware --source-database '(default)' \
  --target-database omi-uc1 --epoch "$FIRESTORE_MIGRATION_EPOCH" --workers 32

# 2. Claim pass: take every queued pre-epoch intent off the live queues in one pass (the live guard does 4 per tick).
python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware --source-database '(default)' \
  --target-database omi-uc1 --epoch "$FIRESTORE_MIGRATION_EPOCH" --apply --claim-only --workers 32

# 3. Drive. Rerun while it exits 2; stop when it exits 0 or 3.
python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware --source-database '(default)' \
  --target-database omi-uc1 --epoch "$FIRESTORE_MIGRATION_EPOCH" --apply --workers 32
```

**Order.** The claim pass runs before the drive, and every drive run claims again before it drives. The drive takes
intents in `changed_at` order, oldest first: each owner's intents run serially, oldest first, under that owner's
account gate, and owners run in parallel (`--workers`), started in the order of their oldest intent. Receipt retries
that the drive creates are parked as `migration_epoch` rows and are driven by the next run.

Stdout is one JSON line of counts, with no identifiers (progress goes to stderr):

- `rows_scanned` and `rows_scanned_by_kind`;
- `outcomes`;
- `remaining_eligible`: pre-epoch intents the drive can still take;
- `unresolved`, `unresolved_by_cause` and `unresolved_receipt_retries_by_cause`: every pre-epoch, non-account row still
  stored on `omi-uc1`, receipt retries included, by `dead_letter_error` (`queued` when it has none). The rows
  themselves are the record, so every run recounts them;
- `max_intents_per_owner`;
- `intents_per_second`.

It skips `account_deleted` intents (the live sweep owns them) and dead letters with other causes, and counts them in
`classes`.

Exit codes of an `--apply` drive: `0` custody complete, `2` rerun (eligible rows left, a retryable error or a failed claim), `3` the drive is done but unresolved rows remain. A row relabelled with
another cause, such as `scope_history_ambiguous`, is not driven again, and it keeps the run at exit 3.

**History-lost erasure (SCA-6348, David's ruling of 2026-12-12).** nam5 PITR was disabled on 2026-12-07, so 36
`recording_policy` intents dead-lettered `receipt_history_unavailable`: their copied receipts could no longer be dated
at the epoch. `HISTORY_LOST_ERASE` in the script pins those intents by `sha256(intent id)`; no other intent, cause or
receipt retry is admitted. The claim pass relabels a pinned intent to `migration_epoch` (and clears `due_at` and
`execute_at`), and the drive gives it a `HistoryLostOrigin`. When the epoch read is unavailable, a copied receipt that
the source no longer has counts as created before the change, so it is erased. A receipt written on the target after
the epoch keeps its own create time. The origin also erases a receipt with no proven recording lane instead of refusing
it as `recording_lane_unproven`. Every other fence (account gate, legal holds, generation-pinned delete) still applies.

**Deadline.** Scope history in the source lasts as long as its PITR window: 7 days on nam5. An intent whose scope
document changed after its Commit can be certified only within that window. After it, the intent dead-letters
`scope_history_unavailable`. Past one hour, the source serves only whole-minute reads. The drive then reads the scope at
the first whole minute at or after the Commit, and accepts it only when that version was written at or before the
Commit. A write inside that minute, or a document missing at it, dead-letters `scope_history_ambiguous`. Run the drive
right after the flip.

**Stall.** If two drive runs in a row end with the same `remaining_eligible` and `unresolved`, or the same `error:*`
outcomes, stop. Each intent keeps its cursor (`namespace_index`, `after`), so a later run resumes where it stopped.
Keep nam5 `(default)`, its PITR setting, and every unresolved row on `omi-uc1` as they are, and post the last JSON
line on SCA-6184.

**Cost and throughput.** One sweep step reads one page of at most 100 of the owner's receipts under one account-gate
unit, starting after the last receipt it handled.

- Per intent: one source intent read and one or two source scope reads.
- Per page with no match: one target page read (up to 100 documents) and one account-gate unit.
- Per candidate receipt: one source `create_time` read. A receipt that TTL has since removed from the source adds one
  source read at the epoch.
- Per erased receipt: the normal erase transactions, plus a fresh page read and account-gate unit for the next step.
- Target reads per intent are therefore about R + 100 × (matches + 1), where R is the owner's receipts across both
  namespaces. The dry run's `rows_scanned_by_kind.receipts` gives the measured total before `--apply`.
- The intents of one owner run serially under that owner's account gate. Owners run in parallel (`--workers`).
- Measured on the emulator with 1,000 intents, 200 owners and 300 receipts per owner (one match per owner): 2.2
  intents/s at 8 workers and 5.1 intents/s at 32 workers, about six sweep steps per intent.

**Done check.** Custody of the cutover cohort is complete only when an `--apply` drive exits 0, printing
`remaining_eligible: 0` and `unresolved: 0`. `remaining_eligible: 0` alone is not enough.

- Reconciliation owner: Omi Control Owners (Sol), batch custody. On exit 3 it posts `unresolved_by_cause` and
  `unresolved_receipt_retries_by_cause` on SCA-6184 and resolves each row.
- Legacy intents whose nam5 history is gone are erased without proof under SCA-6348 (David, 2026-12-04). Other causes
  follow the recovery section of the
  [batch-privacy window change](../listen_pusher_pipeline/changes/2026-11-24-batch-privacy-window.md).
- A row leaves the count only when it is removed: a completed erasure, or a superseded intent with proof. Rerun the
  drive after reconciliation; it writes nothing when nothing is eligible.
- After an exit 0, `FIRESTORE_MIGRATION_EPOCH` can be removed from both services.
