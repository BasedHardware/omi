# Audio cleanup custody

Routine cleanup cannot use elapsed time or a terminal failure as permission to
delete accepted source audio. The October 2026 incident exposed a 480-second
timer started immediately after the legacy sync signed URL was minted, before
the provider returned. Batch cleanup was accidentally stalled by URI-less
receipts; repairing that exception without a preservation gate would release
incident-window originals.

## Legacy sync

The segment path no longer schedules a timer. Before decoding removes local
originals, the coordinator binds their SHA-256 to the content-addressed raw
archive paths returned by admission. On all-success completion it adds staging
MD5 checksums, then writes `staging_custody` beside the result in the same
owner-fenced content-ledger completion transaction. This bookkeeping is not
returned in the client result. Receipts larger than 128 KiB are omitted and
staging stays retained.

Cleanup rereads that ledger, requires an exact job and valid all-success result
(including no held audio), and verifies every original archive still exists
with matching plaintext SHA-256 metadata. It checks the original capture
window, compares each staged object's MD5 and deletes only its observed GCS
generation. A changed staging generation, missing archive, denied read, missing
receipt, partial result, failed job or old job without proof retains the object.
Cleanup errors do not change the successful transcript result. Derived VAD
blobs are covered by the same receipt and every original archive check.

This is a metadata custody proof based on the existing immutable raw-archive
writer, not a fresh decode/playback certificate. It does not prove that every
archived source sample appears in the transcript. Jobs without an original
archive (including consent-off paths and historical receipts) do not acquire
routine source-deletion authority. Zero-VAD early completions currently retain
staging too. No long timer or bucket lifecycle is introduced as a substitute.

## Chat voice staging

Chat voice audio is single-request STT transport scratch, not a durable chat
attachment, recovery copy or playback source. Uploading and signing no longer
starts its 480-second deletion clock. The synchronous consumer that owns
VAD, backend signed-URL download and bounded provider retries schedules cleanup
only when that work reaches success, expected silence or a terminal failure.
Cancelling an async SSE caller does not cancel its executor worker, so cleanup
remains pending until the worker actually exits. The unchanged signed URL
expires after 15 minutes; exceeding it is a terminal consumption failure, not
a reason to renew the URL or retain the object for another consumer.

Every cohort uses `BUCKET_TEMPORAL_SYNC_LOCAL` for this staging traffic. Chat
multipart paths no longer acquire an owner UID merely to participate in the
regional-cache cohort, and decoded chat paths no longer redirect to
`BUCKET_AUDIO_DERIVED`; there is no cohort-dependent storage-location change.
Erasure still checks both configured destinations for supported layouts.

Each URL preparation returns the admitted bucket and uploaded GCS generation.
Ordinary cleanup deletes only that generation, so a stale attempt cannot remove
a replacement staged at the same path. Signing failure schedules the admitted
generation immediately; an upload exception without generation proof has no
routine deletion authority. Local/offline providers without GCS generations
retain their existing path-delete behavior.

Account erasure stays authoritative and immediate across the `syncing/{uid}/…`
and `/tmp/{uid}_…` chat layouts in each configured temporary/derived bucket.
Those uploads are owner-fenced against account deletion. The multipart wipe
parses the generated UUID separator to distinguish UIDs containing underscores,
then verifies no exact-owner objects remain without treating another owner's
shared text prefix as a deletion target or a failed verification. That owner
predicate covers the erase listing and the verification listing; every selected
generation still uses the account-erasure hold checks and generation
preconditions, never a second unfiltered prefix expansion. Derived transcript
messages keep their existing chat-retention semantics.

New chat scratch uploads carry a per-object GCS `customTime` one day after
upload. The process-local janitor remains early, best-effort cleanup, while the
checked-in `deploy/storage-lifecycle/voice-scratch-lifecycle.json` supplies the
durable backstop: only objects with that explicit stamp match its
`daysSinceCustomTime: 0` Delete rule once the stamped date is reached. Legacy
sync/capture objects without `customTime` do not match, and no historical sweep,
consent change or retroactive deletion is permitted.

The source declaration and tests do not establish a live backstop by themselves.
Before promotion, the release owner must ensure that exactly this scoped rule is
present on the serving `BUCKET_TEMPORAL_SYNC_LOCAL` target and retain a passing
`--require-voice-scratch-backstop` metadata receipt. Privacy erasure
continues to bypass the stamped date and removes selected generations
immediately. Soft-delete/versioning and serving-metric readbacks below also
remain release prerequisites; missing policy, retention holds or failed readback
block any bounded-retention claim and shipment.

## Capture-window hold

`AUDIO_CLEANUP_HOLD_ENABLED` defaults to `true`; only the explicit value `false`
disables the hold. `AUDIO_CLEANUP_HOLD_WINDOWS` is a comma-separated list of
timezone-qualified, inclusive `start..end` capture windows. Its default is:

```
2026-10-22T13:36:30Z..2026-10-24T07:16:00Z
```

The shared policy holds overlapping ranges, invalid/empty configuration and
missing or calendar-invalid capture provenance, including epoch-milliseconds
misreported as seconds. An unknown end is treated conservatively: a source
that starts before a window ends can overlap it. Thus legacy sources with only
a filename timestamp can remain held outside the exact incident start until
their end is certified. New batch artifact receipts include capture time and
duration; older receipts fall back to their job's capture metadata. Missing
jobs retain artifacts.

Before any routine or receipt-driven erasure, the receipt's `owner_key` must
match the canonical hash of its nonempty `owner_id`. Inconsistent rows are
flagged `cleanup_error=owner_mismatch`, retain their URI and leave the due
query. An untrusted erasure flag cannot grant authority to delete another
owner's data. A fallback job must have the same owner before its capture range
is trusted; inconsistent associations are flagged `capture_owner_mismatch`.
Direct owner-wide privacy purges remain authoritative.

Privacy erasure also pages artifacts by `owner_id`, using a single-field,
100-row bounded query. Thus a missing or inconsistent denormalized owner key
cannot hide a parked receipt from account or conversation erasure. Conversation
membership still filters each artifact, including segment bindings; other
owners and conversations are untouched. The configured owner-scoped URI guard
runs before metadata repair. A foreign reference fails the purge without
acknowledging deletion or granting another owner cleanup authority.

For an upload still in flight, privacy erasure first removes the current object,
then retains a canonical owner identity and explicit erasure outbox until the
bounded upload deadline, removing any receipt TTL. Its next cleanup bypasses the
hold and erases a late object. A verified URI-less erasure row removes metadata
without inventing an object path; ordinary URI-less receipts remain flagged.

Held batch rows retain their URI, lose any receipt TTL and re-enter the due
queue in one hour. This rotates a held first page so unrelated cleanup keeps
progressing. A URI-less receipt is flagged with `cleanup_error=missing_uri`,
removed from the due query and has its TTL removed for investigation; it is not
treated as a successful delete. Logs report bounded reasons without owner,
object or content identifiers.

The kill switch releases *only the window hold*, not legacy durable-success
or checksum/generation gates. Already parked batch rows recheck within an hour.
Do not remove the hold before the incident owner has reconciled custody. Keep
URI-less receipts for the repair owner; this change does not guess their URI or
erase their metadata.

## Bucket-policy release prerequisite

An application receipt does not stop a GCS lifecycle deletion. Historical
one-day lifecycle assumptions are not current policy guarantees:
a read-only metadata check on 2026-10-24 at 21:24Z found `syncing-local`
metageneration 15 with no lifecycle rule. Recheck policy before promotion;
source tests cannot establish live bucket configuration.

### Install and verify the chat voice backstop

From the repository root, export `BUCKET_TEMPORAL_SYNC_LOCAL` as the bare bucket
name resolved from the release candidate. For each distinct serving target, use
Release Application Default Credentials with `storage.buckets.get` and
`storage.buckets.update` on that bucket. Preview first and record the starting
rule count and scratch rule count in the release record.

```bash
backend/.venv/bin/python -m backend.scripts.voice_scratch_lifecycle --bucket "${BUCKET_TEMPORAL_SYNC_LOCAL:?}"
backend/.venv/bin/python -m backend.scripts.voice_scratch_lifecycle --bucket "${BUCKET_TEMPORAL_SYNC_LOCAL:?}" --write
```

The command reads raw lifecycle rules, appends the exact checked-in rule if
absent, and patches only lifecycle with a metageneration precondition. It
reads back the rule list and verifies that every prior rule is preserved. If
the precondition fails, preview the current policy before retrying. Repeat
the preview and confirm `no_change` with `scratch_rules_before: 1`. Repeating
the apply also returns `no_change` without a write.
[Cloud Storage bucket PATCH reference](https://docs.cloud.google.com/storage/docs/json_api/v1/buckets/patch)

Run `backend/scripts/check_sync_staging_lifecycle.py` through a read-only agent
tier, with the release candidate's resolved bucket configuration. The guard
audits every configured `BUCKET_TEMPORAL_SYNC_LOCAL`, `BUCKET_AUDIO_DERIVED`
and `BUCKET_BATCH_PIPELINE`; repeated `--bucket` arguments supplement those
targets. Include any additional configured staging target absent from the
audit environment.

```bash
source ~/.local/bin/gcp-agent-env.sh ro-prod
# Export BUCKET_TEMPORAL_SYNC_LOCAL from the release candidate in this shell.
backend/.venv/bin/python backend/scripts/check_sync_staging_lifecycle.py --require-voice-scratch-backstop
```

`--require-voice-scratch-backstop` additionally requires the exact permitted
`daysSinceCustomTime` Delete rule on `BUCKET_TEMPORAL_SYNC_LOCAL`. The audit
requires that variable in this mode and accepts an unset `BUCKET_AUDIO_DERIVED`.
The voice target fails on an ordinary age Delete, a widened Custom-Time
condition or a missing backstop.

Keep its timestamped JSON receipt before the lead-owned post-T3b promotion. It reads bucket
metadata only and emits counts, metagenerations and policy digests, with no
bucket/env values, prefixes or provider diagnostics. Missing metadata and
bucket retention/default holds that could block privacy erasure fail the guard.
Lifecycle `Delete` actions fail it too, except on a bucket named in
`deploy/storage-lifecycle/retention_contract.json`: there a `Delete` may not
reach a protected prefix sooner than the longest hold plus margin (an
unbounded or pending-ruling hold forbids any), and noncurrent-only deletes are
allowed. The receipt's `ceilings` list reports soft delete, versioning and cache
ages beyond the contract's ceiling without changing PASS/FAIL. The same JSON is
the threshold source for the workspace drift and retention checks. It never
lists, reads, copies or restores objects, changes policy, or uses the
interactive human identity.

Do not substitute a GCS retention lock or object hold for this application
hold: privacy erasure must remain possible immediately. The rollout lead owns
any separately authorized policy remediation and must not promote an unsafe
or unaudited staging target.

### Roll back the chat voice backstop

Roll back the code that stamps scratch uploads through Release. If the release
record shows this rollout added the rule, use the Release credentials and the
same bucket to preview and remove that exact rule from the current policy.

```bash
backend/.venv/bin/python -m backend.scripts.voice_scratch_lifecycle --bucket "${BUCKET_TEMPORAL_SYNC_LOCAL:?}" --remove
backend/.venv/bin/python -m backend.scripts.voice_scratch_lifecycle --bucket "${BUCKET_TEMPORAL_SYNC_LOCAL:?}" --remove --write
```

Repeat the removal preview and confirm `no_change` with `scratch_rules_before: 0`.
Keep the readback receipt and rerun the read-only policy audit without
`--require-voice-scratch-backstop`. Cloud Storage can take up to 24 hours to
stop executing the previous lifecycle configuration.
[Cloud Storage lifecycle configuration delays](https://docs.cloud.google.com/storage/docs/lifecycle)

## Privacy precedence and release

Explicit boolean `erasure_requested` batch cleanup bypasses the hold. Direct conversation/account
purges, including owner-scoped all-version GCS erasure, do not call the routine
hold or the legacy success verifier. Privacy erasure remains immediate and
retryable, even for incident artifacts or unknown capture timestamps.

**Disclosed exception: the regional derived bucket.** David decided on 2026-12-03 (SCA-6215) to keep the
7-day soft delete on `BUCKET_AUDIO_DERIVED` (`omi-audio-derived-uc1`), not 0. Erasure still removes every
live and noncurrent object there immediately, and nothing serves or reads the removed copies. For up
to 7 days, though, each one remains recoverable by a bucket administrator as a soft-deleted object, and
then expires. Erasure of that bucket therefore completes physically within 7 days, not at deletion
time. A deletion verification must report derived-bucket soft-deleted copies as "pending soft-delete
expiry" with their deletion times, never as complete physical erasure. Voice evidence is staged in the
batch staging bucket, not here. The canonical buckets keep the immediate-erasure rule above.

The rollout lead owns merge and deployment after T3b. First deploy the backend
image to every API role serving conversation/account privacy erasure, including
backend, so owner-index artifact purges are reachable before cleanup can park
malformed legacy keys. Then deploy backend-sync, backend-sync-backfill and the
batch-serving integration host. Pusher/listen outbox changes are owned separately. No workflow,
production env, bucket retention, restore or historical data mutation is part
of this change. Old daemon timers already resident in an old process disappear
only when that process is replaced.

After release, verify the running release identity on every serving revision,
check `sync_staging_cleanup` and `batch_cleanup` reason logs, confirm the
incident artifacts remain present, confirm non-held cleanup advances, and run a
privacy-erasure synthetic canary through the approved release harness. Source
tests and CI do not establish deployed artifact preservation or playback.
