# As-captured audio and backend-sync cost trial

David approves cohorts and Release deploys and ramps. Canonical capture defaults
to `BUCKET_PRIVATE_CLOUD_SYNC` (US multi-region). Step 3 can route eligible new
writes to `BUCKET_AUDIO_CANONICAL_REGIONAL` (us-central1). Canonical retention
and user-requested conversation and account deletion apply in both buckets.
Training use is **not authorized** by storage consent. No age deletion or
historical rewrite is part of this change.

## Phases and compatibility

Per David's 2026-10-22 as-captured ruling (P71), `AUDIO_ARCHIVE_LIVE_ENABLED`
and `AUDIO_ARCHIVE_READ_ENABLED` default **on** as fleet kill switches: the
original Opus capture is dual-written next to the decoded PCM everywhere, and
readers prefer it, without a percent cohort. Setting either to `false` is the
rollback. The remaining phases stay default-off staged rollouts behind their
enable plus the common deterministic cohort (`AUDIO_ARCHIVE_PERCENT` (0) and injected `audio-archive` Firestore membership) — except REGIONAL_CACHE,
which ramps against its own percent (`AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT`)
because COALESCE pins the shared `AUDIO_ARCHIVE_PERCENT` at 100 fleet-wide:

| Enable | Behavior |
| --- | --- |
| `AUDIO_ARCHIVE_LIVE_ENABLED` (default on) | Dual-write original Opus WAL packets or lossless PCM FLAC alongside today's PCM. Packs are bounded at 16 MiB, partitioned by owner/conversation/UTC hour/channel; tails flush on disconnect. |
| `AUDIO_ARCHIVE_READ_ENABLED` (default on) | Prefer checksum-verified raw coverage for span-bearing legacy chunks in merge, playback, and final-pass consumers of the shared decoder. Missing/incomplete raw keeps PCM. |
| `AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED` + `AUDIO_ARCHIVE_REGIONAL_CACHE_PERCENT` (default off/0) | Route merged/playback caches, sync renditions and new intake staging to `BUCKET_AUDIO_DERIVED`. Canonical capture uses its own routing controls. Ramps against its own percent (not `AUDIO_ARCHIVE_PERCENT`, which COALESCE pins at 100, or the enable flag would be an instant 100% cutover). |
| `AUDIO_ARCHIVE_REGIONAL_CHUNKS_PERCENT` (default 0; pusher only; also needs `AUDIO_ARCHIVE_REGIONAL_CACHE_ENABLED`) | Route new pusher PCM chunk batches (`chunks/…batch.*`) to `BUCKET_AUDIO_DERIVED`. These are renditions of raw-live packs, whose canonical routing has its own destination and percentage. Readers list and resolve both buckets; the merge copies inside the chunk's own bucket, deletes sweep both, and the v2 collision check covers both. Before admitting anyone: the derived bucket has no lifecycle `Delete` rule that can reach `chunks/` (the `merged/` and `playback/` cache rules are fine) and has its 7-day soft delete, and the batch worker has `audioDerivedBucket` set with read IAM on that bucket. Otherwise retained-audio references to it are refused. Roll back the percent to 0 and keep `BUCKET_AUDIO_DERIVED` configured. |
| COALESCE (always on; `AUDIO_ARCHIVE_COALESCE_ENABLED` retired 2026-11-09) | Share concurrent identical file rebuild results, including failures; released admission permits retry. Existing fingerprint-named Cloud Tasks and distributed conversation leases still cover cross-instance rebuilds. |

Stored-format decode support is permanent, with raw playback gated by READ.
Retain READ for any owner with raw-only historical audio. Regional rendition
reads survive write rollback. Keep destination bucket configuration while
old objects/tasks exist.

The pusher always writes the decoded PCM16 chunk. The dark phase that skipped
that write once raw-live coverage verified (phase C) was retired on
2026-11-30 without ever ramping: the durable audio outbox and lossless PCM
compaction (c6f8c99c767) replaced it. The durable outbox queues supervised
60-second part commits within each hour without blocking the receive/STT loop,
and the archive tail flush runs after STT drain, outside its shutdown deadline.
Whole-pack capture-PCM hashes allow identity verification across stateful Opus
decoder boundaries without requiring a second lossy encoding. No device WAL
retention capability is assumed, and no uplink is paused.

Metadata includes codec/rate/channels/frame size, device/firmware/app version,
capture bounds, frame and gap counts, conversation link, storage consent scope,
state/version and plaintext SHA-256. Missing old-client provenance is explicitly
`unknown`, not a fabricated firmware, clock, gap-free assertion or training
permission. Optional `X-Omi-Firmware-Version`, `X-Omi-Device-Model`, and existing
`X-App-Version` carry upload provenance. Live sockets accept the corresponding
headers and `X-Omi-Audio-Consent-Version`. Auto-assigned sync archives carry
`sync_job_id` and append completed `conversation_ids` under the owner fence;
a multi-conversation original has no invented singular owner link.
Enhanced protection encrypts unchanged canonical bytes. PCM captures use FLAC;
playback resampling is a rendition operation only.

## Lead provisioning (do not run in tests)

Choose an environment-owned regional bucket in the **customer data project**;
do not substitute the compute project's identity/data plane. Example placeholders:

```sh
source ~/.local/bin/gcp-agent-env.sh prod-operator
export AUDIO_DERIVED_BUCKET='<approved-regional-bucket>'
gcloud storage buckets create "gs://${AUDIO_DERIVED_BUCKET}" \
  --project=based-hardware --location=us-central1 \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://${AUDIO_DERIVED_BUCKET}" --soft-delete-duration=7d  # David 2026-12-03 (SCA-6215); see audio-cleanup-custody.md
gcloud storage buckets update "gs://${AUDIO_DERIVED_BUCKET}" --no-versioning
```

Grant the existing customer-data runtime identity object access, through the
approved IAM path. Set `BUCKET_AUDIO_DERIVED` on all readers/writers/deletion
workers before enabling the cache cohort. Apply lifecycle expiry only to
`merged/` (3 days), `playback/` (30 days), and `syncing/` (1 day). Sync rendition
`chunks/` must remain available until a qualified original-file playback adapter
can regenerate it; do not add a deletion TTL to that prefix in this trial.
Do not change canonical lifecycle/retention policy. Existing legacy staging's
seven-day soft-delete residue cannot be purged early; deletion verification must
report it separately rather than claiming physical erasure.

First deploy this SHA at the memory limit declared for `backend-sync` in
`backend/deploy/ops/prod.yaml` through GitHub Actions. For a
separate memory trial, the lead creates a tagged **no-traffic** revision at
the trial size from that already-built same-SHA image, routes at most 5% to it
and waits ≥12h. After qualification, record the production limit in
`backend/deploy/ops/prod.yaml`. Use the config train to change or restore
the limit on the serving image. Normal production deployments read the
same ops value. Development keeps the action's `8Gi` default and the manual
workflow's `BACKEND_SYNC_MEMORY` override.
Watch memory peak, OOMs, queue age and retry rate; 4.9 GiB is an observed sample
peak, not qualification for the largest batch. At 6Gi the 1-min per-instance max was
4.74 GiB on 2026-10-25 and at most 3.96 GiB from 10-27 to 11-02, so a 5Gi trial
qualifies only after a weekday peak stays at or under 3.5 GiB.

## Cost model and receipt

C023 October 7–11 baseline: **$173.12/day**, 4.223M billed instance-seconds,
2 CPU/8 GiB. Planning after adoption is ~$170/day; proven savings are zero.
Do not multiply the sampled 90% merge HTTP-time share by the full bill.

| Lever | Expected/modelled daily saving |
| --- | --- |
| 8→6 GiB | About **$13/day** net at unchanged billed seconds; unqualified at batch peaks. |
| Rebuild coalescing | `$173.12 × duplicate billable fraction removed`; fraction unmeasured, conservative booked value **$0/day**. Counter measures calls, not billed seconds. |
| GPU callbacks | **$0/day implemented/credited**. Current Parakeet `/v1/transcribe` and `/v2/transcribe` return inline results and have no durable submission/result callback contract. Async HTTP alone still bills Cloud Run waits. A durable idempotent GPU job/result store and authenticated callback are prerequisite; do not acknowledge sync completion before that result is checkpointed. |

GCS measured baseline: replication **$54.89/day**, Class A **$65.82/day**
(all buckets); main audio shares $49.57/$50.46. Raw 13.2 vs PCM 115.2 MB/hour
is a synthetic format experiment (88.5% smaller), not a fleet bitrate or daily
savings forecast. Regional cache writes avoid new multi-region replication.
Bounded/hour-pack final writes do not erase initial PCM PUTs in dual-write or
initial fragment PUTs; never book the proposed 60→1 PUT saving before observing
actual object counts. At-rest storage is excluded from the worn-hour receipt.

Prometheus: `omi_audio_archive_objects_total{source,codec}`,
`omi_audio_archive_bytes_total{source,codec}`,
`omi_audio_archive_rebuilds_coalesced_total`; failures use shared
`omi_fallback_total`. Compare closed-day billing replication/Class A/Class B,
backend-sync instance-seconds, memory, retries and completed worn-hours with the
same 7-day baseline. These counters are operation evidence, not billing dollars.

## Qualification and rollout

1. Hermetic replay: `printf '%s\n' tests/unit/test_sync_ingest_archive.py tests/unit/test_mobile_standard_batch.py tests/unit/test_owner_storage_purge_and_gate.py tests/unit/test_audio_merge_tasks.py > /tmp/archive-tests.txt`; run `BACKEND_UNIT_TEST_FILE_LIST=/tmp/archive-tests.txt bash backend/test.sh` (macOS native Opus also needs `DYLD_LIBRARY_PATH=/opt/homebrew/lib`). No test calls live Firestore or production APIs.
2. David's canary: client WAL/container SHA-256 must equal canonical metadata and downloaded bytes for standard protection. `sha256sum <client-wal> <downloaded-object>`; download with `gcloud storage cp "gs://<canonical>/<canary-object>" <local-file>`. Enhanced protection compares decrypted plaintext inside the authorized harness, never prints keys. Compare packet list and decoded sample count too; PCM compares lossless FLAC samples.
3. Use the lead's owned capture/playback harness for one raw-only conversation: measure cold/warm playback first-byte and complete latency, duration, gaps and duplicate ranges, and a successful batch final pass. No ad hoc authenticated `api.omi.me` user calls.
4. Delete that canary account through the supported product flow. Read-only verification: `gcloud storage ls --all-versions "gs://<canonical>/raw-live/<uid>/**"` and equivalent `raw-sync/`, `raw-mobile-batch/`, `chunks/`, `audio/`, `merged/`, `playback/`, `syncing/` in every configured bucket. Expect no live or noncurrent objects. The derived bucket keeps soft-deleted copies for up to 7 days after deletion (see audio-cleanup-custody.md); verify that each one's soft-delete time is the deletion time and that none outlives 7 days, and report any other soft-deleted residue separately.
5. Measure bytes/worn-hour and committed raw coverage; hold the ramp if committed coverage, provenance, playback or deletion fails. Read replication/Class A deltas from the closed billing day, not counters alone.
6. For the archive phases above: David → at most 5% → wait at least 12h with gates green → all. Roll back its enable to false (retain READ for raw-only history), retain bucket URLs, and verify fresh sessions again. No rollout or deployment was executed by this PR.

Conversation deletion also purges linked originals (including a shared multi-conversation upload),
raw-live packs, chunks, merged and playback objects in both buckets and all generations.
Missing regional destinations log and retain the existing bucket/handler.
Consent-off mobile uploads are accepted without cloud archival.

## Step 3 canonical regional routing

The production values request independent 1% WAL and raw-live cohorts for new
reservations on `omi-audio-canonical-uc1` (SCA-6559, ruling: R-20261215-01).
Release verifies the reader fleet **before** allowing any writer to use
nonzero percentages. Use the same values with both percentages at 0 for
reader qualification. Check the bucket is Standard in us-central1, versioned,
with soft delete off, no lifecycle, uniform access and public access prevention.
Before either percentage goes above zero, require a PASS from the read-only
Release tier with the successor binding set, running
`BUCKET_AUDIO_CANONICAL_REGIONAL=omi-audio-canonical-uc1 python backend/scripts/check_sync_staging_lifecycle.py`.
Verify mixed-history playback, recovery, final pass, hold and erasure, including
retries across rollback. A missing rehearsal namespace does not block a
hermetic replay. Keep production writes gated on actual reader and IAM coverage.

### Raw-live custody

Keep `BUCKET_AUDIO_CANONICAL_REGIONAL` bound and
`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED=true` on custody writers,
playback, recovery, batch and privacy workers. The batch chart is read-only for
these routes and keeps its write percentages at zero. Check effective values
on every serving revision and worker before enabling the write cohort.
After a clean canary, Release expands each write percentage to 100%.
On permission failure, missing or mismatched bytes, hold/erasure failure or
custody regression, return `AUDIO_CANONICAL_REGIONAL_WAL_PERCENT` and
`AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT` to 0. Retain both bindings
and discovery for prior assignments. No historical audio moves.
**Raw-live without a deploy (`_ramp_ceiling`, SCA-6559).** The reader takes
`min(env percent, ceiling)`, so this only lowers. From `backend/`, on the
`prod-operator` tier:

```bash
python scripts/rollout/ramp_set.py --env prod --show-ceiling
python scripts/rollout/ramp_set.py --env prod --ceiling canonical-regional-raw-live=0 \
  --expected-revision <revision> --actor <who> --reason <token> --apply
```

New reservations go to the private bucket within 60 s; earlier reservations keep
their bucket. Verify `omi_ramp_ceiling{name="canonical-regional-raw-live"}` is 0
on every backend, sync, integration, listen and pusher revision, and no new
regional reservation. A process whose image predates the gauge ignores the
ceiling. Go `pushd` live custody and `listend` direct read only env: neither may
serve raw-live writes until it reads this document. WAL is not covered.
Set git's env percent to match, then clear with `--clear-ceiling
canonical-regional-raw-live --release-go <receipt>`. Never delete the document:
an absent document means the env percent applies.

The cohort applies to new conversation-linked custody packs and their
manifests. Retries keep the destination reserved before the first PUT.
Unlinked and non-custody archive writes continue on the private bucket.

Playback discovers earlier objects from the private bucket and regional
objects from committed Firestore receipts with both generations. Roll back
new assignments with the percentage at 0. Keep route discovery enabled and
the destination configured.
The privacy sweep checks both destinations for live, noncurrent, and
unreceipted copies of the media and manifest. Exercise mixed history, a
manifest failure across rollback, and conversation and account deletion under
a held and later released canary before ramping. Release runs that check with
`ERASE_DRILL_APPROVED=1 python backend/scripts/regional_erase_drill.py run
--tenant erase-drill-<id> --control erase-drill-<id>-ctl` (`preflight` first);
it writes synthetic owners through the serving writers and posts a JSON receipt.

Compare native GCS requests (WriteObject, ReadObject and ListObjects), bytes
and replication spend per committed audio hour. Include the Firestore route
reservations, receipt publications, and reads in the cost of the cohort.
Track the derived-chunk LIST retry fix independently.

## Coexistence with verified owner packs (#21544)

The independent `AUDIO_CANONICAL_PACKING_ENABLED`/`BUCKET_CANONICAL_AUDIO`
forward archive remains intact. `merged_into` links owner packs before donor
cleanup; a failed link aborts cleanup. Mobile forwarding follows a successful
primary raw commit and remains best-effort. If both archive systems are
enabled, count those forward PCM bytes in the receipt; a per-leg byte figure must
not be claimed for total storage across both systems.
