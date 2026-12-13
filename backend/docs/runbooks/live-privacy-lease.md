# Live privacy lease and global privacy epoch (SCA-3508 L1)

`database/live_privacy_lease.py` lets a backend-listen or pusher socket answer its
non-transactional owner checks (`external_write_fence`, pre-write tombstone checks) from an
allow-only lease. Each storage operation reads the owner's batch privacy token. Fenced writers
rotate that token, so they need no procedure. Use this page only for edits that bypass the
fenced writer: the Firebase console, gcloud, imports, and PITR restores.

## Switches

| Env | Values | Effect |
|---|---|---|
| `LIVE_PRIVACY_LEASE` | `off` / `shadow` / `on` (unknown = off) | `off` restores today's reads exactly |
| `LIVE_PRIVACY_LEASE_SERVE_PERCENT` | 0–100 | with `on`, uid-hash cohort served; the rest is shadow |
| `LIVE_PRIVACY_LEASE_TOMBSTONES` | `false` / `true` | tombstone serving; stays `false` until SCA-6041 serves in every Go writer |

All three are declared on backend-listen and pusher in `backend/deploy/runtime_env/_base.yaml`
and the chart values. A live edit alone is reverted by the next deploy.

## Before the shadow window

Write `batch_pipeline_privacy_global/epoch` = `{value: <new uuid4 hex>, frozen: false}` first. Without it, every check is `miss_unavailable` and the lease decides nothing.

Start the 24 h shadow clock only after `live_lease_decision_total{outcome="lease_allow"}` is increasing on both services. The gate needs both:
- zero `lease_allow_live_deny`;
- `increase(live_lease_decision_total{outcome="lease_allow"}[24h]) > 0` per site that will serve.

## Restore (PITR or import)

Reuse must be off on **every participating revision** before the restore starts, not just on
the newest one. Today the participants are backend-listen and pusher (the socket lease). Batch
certificate reuse (`BPP_CERT_MODE`) joins this list once it exists.

1. Set `LIVE_PRIVACY_LEASE=off` (and `BPP_CERT_MODE=off` once it exists) in
   `backend/deploy/runtime_env/_base.yaml` and the chart values, and deploy.
2. Read back every revision that still has a ready pod, on both services. A rollout can leave old ReplicaSets serving for minutes:
   `kubectl -n <env>-omi-backend get pods -l app.kubernetes.io/name=<service> -o json`, then for
   each pod with `Ready=True` read `LIVE_PRIVACY_LEASE` from its container env. Do not continue
   while any ready pod reports `shadow` or `on`, or reports nothing (unset is `off`, but a pod
   whose env you cannot read is not proven off).
3. Confirm from the metric too: `increase(live_lease_certify_total[5m])` is zero on every pod.
   `off` never opens an operation, so a pod still certifying is still running the lease.
4. Restore.
5. Write a new random `value` to `batch_pipeline_privacy_global/epoch` with `frozen: false`. A
   restore may have brought back an older value, so always write a new one.
6. Turn the lease back on with a deploy, and read back the env on every ready pod again.

## Console or gcloud privacy edit

1. Write `batch_pipeline_privacy_global/epoch` = `{value: <new uuid4 hex>, frozen: true}`.
2. Wait until `now > max(privacy_global_epoch_reuse_allowed_until_seconds) + 5` across the
   backend-listen and pusher pods. A pod with no series has not read the epoch and holds no reuse.
   The extra 5 s covers operations that certified just before the freeze
   (`CERTIFICATE_REUSE_SECONDS`). After this cutoff no check is answered from the lease.
3. Writes that **started** before the cutoff may still be in flight: the check passed and the
   storage call is running. Listen archive packs and pusher PCM windows write through
   `archive_capture_bytes` (`timeout=10, retry=None`), but the pusher upload batch
   (`blob.open('wb')`) uses the client library defaults, which retry inside the same check for up
   to 120 s with a 60 s request timeout. Wait another 180 s
   before the edit. A retry loop that re-enters `owner_storage_write_gate` checks again and, past
   `CERTIFICATE_REUSE_SECONDS`, reads the token again, so only the library's in-call retries
   outlive the check. Anything still in flight after the wait is a stuck call; step 5 covers it.
4. Make the edit.
5. If the edit revokes (a deletion marker, a destructive gate, a legal-hold deletion gate or a
   conversation tombstone), run the owner's purge or erasure verification for that uid **after**
   the edit, as a fenced revocation would. That removes any write that started before the cutoff
   and landed after it. A tombstone also gets the live post-write re-check, which deletes exactly
   the generation the late write created.
6. Write another new `value` with `frozen: false`.

While the epoch is frozen, missing, malformed or unreadable, no lease entry is accepted or
minted, and every check reads Firestore live.
