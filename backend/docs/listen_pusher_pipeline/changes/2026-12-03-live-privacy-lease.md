# Live listen and pusher writes reuse a per-socket privacy lease

SCA-3508 live addendum L1 (merge gated on the goal owner's DESIGN: OK on SCA-3508).

Every listen archive pack, pusher PCM window and pusher upload batch is now one *operation*.
- The operation reads the owner's batch privacy token once, after the cached global epoch. The token read is reusable for 5 s; a check after that reads it again.
- Inside an operation, a socket-owned, allow-only lease may answer two kinds of owner check:
  - the non-transactional `external_write_fence` (deletion marker and destructive gate);
  - the pre-write tombstone check.
- The lease is stamped with the token version, the generation and the epoch, and it lasts at most 300 s.

Never answered from the lease:
- transactional fences;
- `fresh=True` reads;
- the connect-time and 30 s watcher marker checks;
- the post-write tombstone re-check.

| Setting | Values | Effect |
|---|---|---|
| `LIVE_PRIVACY_LEASE` | `off` / `shadow` / `on` | `off` and unknown values restore today's reads exactly |
| `LIVE_PRIVACY_LEASE_SERVE_PERCENT` | 0–100 | under `on`, the uid cohort served from the lease; the rest run shadow |
| `LIVE_PRIVACY_LEASE_TOMBSTONES` | `false` / `true` | tombstone checks stay shadow-only until SCA-6041 (Go token rotation) serves |

Shadow metric `live_lease_decision_total{site,outcome}`. The gate needs both:
- zero `lease_allow_live_deny`;
- a nonzero `lease_allow` count, so the lease actually decided during the window.

The epoch document must exist before the shadow window starts. Without it, every check is `miss_unavailable`, and certify skips the token read.

Also in this change, `deletion_marker_cache` can keep found marker statuses (`DELETION_MARKER_FOUND_CACHE`). It ships `false` on every service and job that runs the cache; turning it on needs its own activation readback plan.

[Runbook](../../runbooks/live-privacy-lease.md). Coverage: `tests/unit/test_live_privacy_lease.py`, `tests/unit/test_fsr_s4_caches.py`.
