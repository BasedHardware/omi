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

1. Set `LIVE_PRIVACY_LEASE=off` (and `BPP_CERT_MODE=off` once it exists) and deploy.
2. Read back the env of every revision with ready pods on backend-listen and pusher. Do not
   continue while any serving pod still reports `shadow` or `on`.
3. Restore.
4. Write a new random `value` to `batch_pipeline_privacy_global/epoch` with `frozen: false`. A
   restore may have brought back an older value, so always write a new one.
5. Turn the lease back on.

## Console or gcloud privacy edit

1. Write `batch_pipeline_privacy_global/epoch` = `{value: <new uuid4 hex>, frozen: true}`.
2. Wait until `now > max(privacy_global_epoch_reuse_allowed_until_seconds) + 5` across the
   backend-listen and pusher pods. A pod with no series has not read the epoch and holds no reuse.
   The extra 5 s covers operations that certified just before the freeze
   (`CERTIFICATE_REUSE_SECONDS`).
3. Make the edit.
4. Write another new `value` with `frozen: false`.

While the epoch is frozen, missing, malformed or unreadable, no lease entry is accepted or
minted, and every check reads Firestore live.
