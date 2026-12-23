# Live audio archive capacity and `raw-*` Coldline policy

## Executor bulkhead & scaling bounds

`get_live_archive_executor()` is shared by **durable and best-effort** live archive
encoding and storage within one Python process (`backend/utils/other/live_audio_archive.py`,
with `storage_executor` no longer used in `_write`). `AUDIO_DURABLE_OUTBOX_ENABLED`
defaults to `true` (`backend/config/audio_outbox.py`), so this pool bounds the
default durable path as well as best-effort mode.

The constructor defaults are `max_workers=8` and `max_queue_size=32`
(`wait_on_saturation=False`), which gives a default admission envelope of **40
unfinished submissions per process** (submission 41 raises `ExecutorSaturatedError`
immediately). **8+32 is a default, not a fixed 40-slot bound:** `MonitoredThreadPoolExecutor`
applies `worker_budget()` to `max_workers` and halves `max_queue_size`
(`max_queue_size //= 2`) whenever `worker_directory()` is configured
(`backend/utils/executors.py`), so multi-worker deployments run with a proportionally
smaller per-process bound.

The queue does not add throughput. Each `LiveAudioArchive` instance allows up to four
in-flight packs (`len(self.inflight) >= 4`), so under the default 40-slot bound,
ten archives each holding four unfinished packs can fill the pool (fewer when
`worker_budget()` / `worker_directory()` scale the pool down). This is an admission
illustration, not a supported concurrent-user count. Normal packing, reconnects,
multi-channel capture, storage latency, and simultaneous disconnect flushes change
actual demand.

## Failure semantics & local verification

On saturation, the durable path sets `failed`, records `record_would_drop('raw_pack')`,
retains the original uncommitted pack and frame identity, and propagates
`ExecutorSaturatedError` at `ensure_durable()`. It publishes neither a custody receipt
nor a deferred coverage acknowledgement for that pack; the producer remains
unacknowledged and recovers on retry/client WAL retention. Best-effort mode instead
disables that archive and records a `capacity_exhausted` fallback.

`test_durable_live_archive_saturation_retains_custody_and_propagates_at_barrier`
fills the real pool to `executor._max_workers + executor.max_queue_size`, verifies
rejection, retained custody, barrier failure, withheld acknowledgements, and permit
recovery. This is deterministic correctness evidence, **not a production load test**.

## Deployment-owner approval gate (durable path)

Before rolling out this default `8/32` bulkhead on the default-on durable path
(`AUDIO_DURABLE_OUTBOX_ENABLED=true`), the deployment owner must explicitly approve
the pool sizing in PR #23499 using measured per-process active/queued work, commit
latency, pack arrival rate, reconnect/disconnect bursts, saturation, and raw-commit
failure rates. A rough steady-state requirement is arrival rate below
`effective_max_workers / mean_service_time_seconds`, with separate headroom for tail
latency and bursts. Verify actual process/replica counts, `worker_budget()` /
`worker_directory()` scaling, and downstream storage quotas in the deployed
configuration.

No production traffic measurements or deployment-owner approval are claimed by this
contributor PR; if a deployment owner prefers not to apply the dedicated pool to the
default-on durable path before load qualification, rollback uses the existing
`AUDIO_DURABLE_OUTBOX_ENABLED` flag or scoping the dedicated pool to non-durable
captures only prior to merge.

## `raw-*` Coldline lifecycle payback & deployment behavior

### Automatic development apply vs manual production apply

Merging changes under `backend/deploy/storage-lifecycle/**` to `main`
**automatically applies `development.json` to `omi-dev-private-cloud-sync`** via the
`push` trigger in `.github/workflows/gcp_storage_lifecycle.yml:10-15`. Production
(`omi-private-cloud-sync`) is never auto-applied on merge; it requires manual
`workflow_dispatch` with typed confirmation (`APPLY_STORAGE_LIFECYCLE_PROD`), exact
`release_sha`, and `prod` GitHub Environment reviewer approval.

`prod-regional.json` (`omi-audio-derived-uc1`) is intentionally unchanged:
`canonical_regional_bucket()` refuses `BUCKET_AUDIO_DERIVED`
(`backend/config/record_wal_storage.py:10-14`), and canonical `raw-live/` packs stay
in `omi-private-cloud-sync` (`backend/config/audio_archive.py:100-104`,
`backend/utils/other/storage.py:283-286`).

### Stock figures, Class A transition cost & post-day-30 GET payback

External contributors do not have read access to `gs://omi-private-cloud-sync`, so
exact live object counts, stored GiB per prefix, and post-day-30 GET rates must be
recorded by a maintainer before dispatching `prod`:

```bash
for p in raw-live raw-sync raw-mobile-batch; do
  gcloud storage du -s --readable-sizes "gs://omi-private-cloud-sync/${p}/"
  gcloud storage ls -r "gs://omi-private-cloud-sync/${p}/**" | wc -l
done
```

Published unit economics for evaluating payback once live counts are filled in
(referencing issue `#23470` and GCS list pricing as cited in
`backend/deploy/storage-lifecycle/FORWARD.md`):

- **Observed ingestion rate (`#23470`):** `raw-live/` adds ~45 GiB/day (~1.35 TiB/30d)
  at ~13.2 MB/hr per active connection (~220 KiB per 60s pack; ~55 KiB per 15s foreground
  pack). `raw-sync/` and `raw-mobile-batch/` object counts and GiB stock are **TBD by
  maintainer from the live bucket** (not observable externally).
- **Storage savings (US Multi-Regional `omi-private-cloud-sync`):** Standard
  `$0.026/GiB-month` vs Coldline `$0.007/GiB-month` saves **`~$0.019/GiB-month`**
  (~`$25.65/month` per 30-day cohort of `raw-live/` at 45 GiB/day, compounding monthly
  as older cohorts accumulate; US Regional equivalent is `$0.020 -> $0.004`, saving
  `$0.016/GiB-month`).
- **One-time Class A transition cost:** Coldline lifecycle transitions are billed as
  Class A operations at **`$0.020 / 1,000 objects` (`$0.000020/object`)**:
  - Formula: `one_time_transition_usd = eligible_object_count * 0.000020`.
  - Illustrative `raw-live/` 30-day cohort at 45 GiB/day (~1.35 TiB):
    - If mean pack size is ~220 KiB (60s packs): ~6.4M objects/30d -> ~$128 one-time
      transition fee (~5.0 months to break even at $25.65/mo savings).
    - If mean pack size is ~55 KiB (15s foreground packs): ~25.7M objects/30d -> ~$514
      one-time transition fee (~20 months to break even; a `sizeAboveBytes` floor
      mirroring `chunks/`'s 128 KiB floor should be considered if small packs dominate
      live stock!).
- **Post-day-30 GET / retrieval cost:** Coldline retrieval is **`$0.02/GiB`** plus
  Class B GET operations (`$0.010 / 10,000 ops`) and a 90-day minimum storage duration
  for early deletes (e.g., user erasure within days 30–120). Break-even requires
  post-day-30 monthly retrieval volume under ~`0.95 GiB` read per `1 GiB` stored
  (`$0.019 / $0.020`) — i.e., actual post-day-30 GET rate (from `private_sync_get_metrics`
  / GCS audit logs, **TBD by maintainer**) must be verified low before prod apply.
