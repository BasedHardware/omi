# Firestore migration epoch for delayed batch erasure

Use this when production Firestore is copied into a new database by export/import or another copy, as in SCA-6184
(nam5 `(default)` → `omi-uc1`).

## Why

- A copy sets every document's `create_time` and `update_time` to the copy time.
- The new database has no point-in-time history from before the copy.
- `batch_privacy_late_sweeps` decides receipt erasure from receipt `create_time`, and the scope from history at the
  policy Commit.
- On a copied intent, both inputs are wrong. The intent completes or is superseded with nothing erased, and nothing
  reports the miss.
- `account_deleted` intents do not depend on either input and are not affected.

## Cutover settings

1. Set `FIRESTORE_MIGRATION_EPOCH` to the copy's snapshot time, in RFC3339.
   - For a managed export, use the export operation's `snapshotTime`.
   - Any instant after the last write to the source and before the import starts is correct.
2. Put it in the same revision env as the database switch, on every service that runs the `main.py` reconcile loop
   (`backend`, `backend-integration`).
   - A revision that reads the new database without the epoch can skip erasures silently.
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

- the policy Commit time;
- the scope at that Commit;
- each receipt's `create_time`, read at the epoch when TTL has removed the receipt from the source since.

Run it with:

- the backend runtime env: `JOBSTORE_PG_*`, `BUCKET_BATCH_PIPELINE`, `BUCKET_TEMPORAL_SYNC_LOCAL`, and
  `FIRESTORE_READ_LEVERS` with `bpp_late_erasure_execute`;
- an identity that can write the target;
- an identity that can read the source. Either run before the source read fence, or pass `--source-impersonate`.

```bash
cd backend
# Dry run: no writes. It certifies scope from the source and counts what would be erased.
python scripts/redrive_batch_privacy_migration_epoch.py --project based-hardware \
  --target-database omi-uc1 --epoch "$FIRESTORE_MIGRATION_EPOCH" --workers 32
# Right after the flip: take every queued pre-epoch intent off the live queues in one pass.
python scripts/redrive_batch_privacy_migration_epoch.py ... --apply --claim-only
# Drive them. Rerun until it exits 0 with remaining_eligible 0 (only the drive checks that).
python scripts/redrive_batch_privacy_migration_epoch.py ... --apply --workers 32
```

Stdout is one JSON line of counts, with no identifiers (progress goes to stderr):

- `rows_scanned` and `rows_scanned_by_kind`;
- `outcomes`;
- `remaining_eligible`;
- `max_intents_per_owner`;
- `intents_per_second`.

It skips `account_deleted` intents and dead letters with other causes, and counts them in `classes`.

**Deadline.** Scope history in the source lasts as long as its PITR window: 7 days on nam5. An intent whose scope
document changed after its Commit can be certified only within that window. After it, the intent dead-letters
`scope_history_unavailable`. Re-drive the oldest intents first, right after the flip. Pre-epoch intents run in
`changed_at` order.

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

**Done check.**

- On the target, `dead_letter_error == 'migration_epoch'` counts 0.
- No intent with `changed_at < epoch` and `reason != account_deleted` still has `due_at` or `execute_at`.
