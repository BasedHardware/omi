# Retire the dark AUDIO_ARCHIVE_SYNC_ENABLED archive phase

**What changed.** The `SYNC` phase of `config/audio_archive.py` is deleted with its env key
`AUDIO_ARCHIVE_SYNC_ENABLED`. The registry row moves to `retired:` in `config/feature-flags.yaml`.

- `archive_mobile_batch_raw_files` archives phone batch originals (`audio_omimobilebatch*`) only, under
  `raw-mobile-batch/`. Device sync originals are not archived, as before; the `raw-sync/` writer branch is gone.
- `upload_audio_chunk` and `gap_fill_bucket` write the private sync bucket, as before. `gap_fill_bucket` no
  longer takes `uid`, which only the phase check read.
- Readers, links, staging-custody checks and deletion of any existing `raw-sync/` object are unchanged, and
  sync renditions already in `BUCKET_AUDIO_DERIVED` stay listed and readable.
- The key leaves the runtime env base (backend, sync, backfill, integration, projection pump and the redrive
  job), the Listen and pusher Helm values, and the deployment-setting classification.
- The local Sync Cloud Tasks stack's archived-success scenario uploads a phone batch file, the archived path
  production runs.

**Contract.** The listen and pusher env contract lives in
[`listen_pusher_pipeline.mdx`](../../listen_pusher_pipeline.mdx).

**Why.** The phase was created 2026-10-14 and set `false` on every production service that carried it; its
planned 5% readout never ran.

**Output.** Unchanged for every user: with the phase off, `admitted(uid, 'SYNC')` was false for every account.

**Rollback.** Revert the PR. It restores a phase that stays dark until the key is set to `true`.

**Readback.** Sync upload acceptance, `raw-mobile-batch/` archive writes and sync-job completion rates hold
against the prior 24 h.
