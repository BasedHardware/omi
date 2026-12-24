# Distinguish held audio traffic during the staged rollout

SCA-9994 measured 308,751 GETs for 4,309 jobs in the first 24 hours after
iOS 1870 started serving. All had the same Dart user agent. Use the
existing mobile headers at the backend to see where the bytes went.
[Replay custody and acknowledgement](../sync-and-recovery.md#held-audio-replay-acknowledgement)
are unchanged.

Run both queries at the end of the same full UTC window as the job readback,
starting after the backend serving revision has this change. Compare hourly
rates during the rollout by substituting `[1h]` for `[24h]`.

```promql
sum by (platform, build_band) (increase(omi_held_replay_downloads_total[24h]))
```

```promql
sum by (platform, build_band) (increase(omi_held_replay_download_bytes_total[24h])) / 1e9
```

The store builds have their own bands, iOS `1870` and Android `1877`.
`legacy` is below iOS 1868 or Android 1869. Other builds at or above
those floors share `backoff_capable`. These are release cohorts. They
cannot establish the effective kill switch or identify an OTA patch.
Keep `unknown` visible. Large unknown or missing series make attribution
inconclusive. No header controls access or scheduling.

Each completed HTTP 200 send adds one download and the encoded body size.
Compare the sums with HTTP 200 request logs to check scrape coverage.
Headers, failed requests, interrupted sends and scrape extrapolation can
cause differences. Use the request logs for fleet totals and per-job limits.

For a quick diagnostic, even if **every** distinct fleet job appeared in
one cohort, that cohort could have at most twice the fleet job count at
two downloads per job. For the first window that ceiling was 8,618.
Recompute it each window. If capable builds alone materially exceed it,
investigate queue resets, rollback and multi-device overlap. If older
builds dominate, check release reach. A lower count cannot prove compliance.

Keep the 24-hour gates of under 40 GB, at most two GETs per job and no
rise in aged unresolved or lost recordings against matched baseline cohorts.
The held census alone cannot distinguish new holds from stalled jobs.
Revert the observation change to remove the counters. No migration or app
release is required. [Coverage](../../../tests/unit/test_held_replay_metrics.py)
includes encoding, failed sends and build boundaries.
