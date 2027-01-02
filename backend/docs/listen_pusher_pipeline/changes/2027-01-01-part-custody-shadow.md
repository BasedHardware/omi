# Parts custody: two fixes and a shadow count (SCA-11601, SCA-11216)

Parts custody stays off everywhere: `SYNC_PART_CUSTODY` and `SYNC_PART_TRANSCRIBE` are still `false`.

**Reviews.** A recording whose coverage cannot be read, or whose account is under a legal hold, no longer stops
`recording_parts.sweep`. Its `review_at` moves back by 1 hour, doubling up to 24, and the sweep goes on. It keeps its
audio, and erasing still needs the account gate and two fresh coverage proofs.

**Status after a merge.** `recording_parts.status` raised once a conversation of the receipt was merged. It now follows
the merge (redirect, merge mark or settled merge job) to the living conversation, and answers with the same receipt if
that conversation is readable and no deletion touches the audio's time. Otherwise the route answers 404 and the phone
keeps its copy. The owner's own deletion always wins over a redirect.

**Shadow.** `SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT` (`1` by default and in every manifest) is the percent of refused late
uploads for which `recording_part_shadow` counts what parts custody would do. It covers both `session_mismatch`, also
when answered before staging, and `audio_coverage_unproven`.

- The 409 is already decided. Copying one file into memory may add at most 1 second; the rest runs detached.
- One upload at a time per process, 4 MiB, 10 minutes of audio, 20 seconds. Anything over that is `budget_skipped`.
- It reads Firestore, unit manifests and live packs, and asks workerd for the cuts with `shadow: true`. That request
  takes the same privacy checks, needs no custody switch and cannot carry a readback. It writes nothing.
- An older workerd refuses the field. Until workerd with this change serves, every planned upload counts as `error`;
  start the readout after that.

Metrics, without any identity: `omi_sync_part_custody_shadow_total{branch,outcome}` and
`omi_sync_part_custody_shadow_gap_total{branch,sca11216_gap}`. Every attempt is sampled, so a file the phone retries
counts each time. The receipts that custody would give are `would_receipt`, `silent_only` and the three `coverage_*`
outcomes together. That sum is slightly high: custody also skips uploads that already have a receipt or belong to a
coalesced recording, which the shadow does not check.

## Readout, fixed before the first sample

- **Question:** what share of refused uploads would custody answer with a receipt, and how often is speech longer than
  10 s, outside the 10 s clock edge, in no finished unit?
- **Start:** 1% on backend-sync, on with the deploy. Raise it only if a branch is too small.
- **Enough:** 300 measured uploads in each branch, with `error` and `budget_skipped` together below 10%.
- **Custody may go ahead** if at least 80% of each branch would get a receipt. `coverage_time_only_mismatch` must be
  explained first: those parts would expire after seven days on time alone.
- **Stop** on any rise in backend-sync 409 latency or memory.
- **End:** 2027-01-08. Without a readout by then, delete the shadow.

The setting is an `ops_kill` switch: set it to `0` to stop the count. Anything that is not a percentage also stops it.
