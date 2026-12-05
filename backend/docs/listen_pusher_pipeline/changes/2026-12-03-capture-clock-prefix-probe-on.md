# Capture-clock prefix probe, on at merge

SCA-6365. #27135 added the probe with the switch off. This change turns it on by
default. The [flag registry](../../feature-flag-registry.md) records the
`CAPTURE_CLOCK_PREFIX_PROBE_ENABLED` contract.

## What the probe does

Sync upload admission reads retained capture-clock anchors through
`database/sync_capture_clock.retained_offsets`. Before the probe, that call did a
BatchGet of `users/{uid}/sync_assignment/capture-clock-{scope}` for every scope in
every upload. Almost no owner has an anchor, so nearly all of those reads came back
as billed `NOT_FOUND`.

The probe runs one query first, on the owner's `sync_assignment` collection:
`__name__` from `capture-clock-` up to but not including `capture-clock.`, with
`limit(1)`.

- **Empty result:** the call returns `{}` and costs one billed read.
- **Any row:** the unchanged BatchGet runs, with the same validation and the same
  error on a malformed anchor.

A probe error propagates the same way a BatchGet error does: `FutureCaptureRetry`,
a 503 that keeps local audio and retries. An error is never treated as empty.
`frozen_offset` is unchanged and stays the authority for each offset.

#27135 holds the custody argument and the emulator evidence: reference-typed
`__name__` bounds, prefix selection, and an anchor created right after an empty
probe.

## Enablement

The probe is on at merge. `prefix_probe_enabled()` reads the switch through
`config.refactor_modes.default_on`, so unset means on. Backend, backend-sync,
backend-sync-backfill and backend-integration declare
`CAPTURE_CLOCK_PREFIX_PROBE_ENABLED: {value: 'true', category: ops_kill}` in
`deploy/runtime_env/_base.yaml`.

The Pipeline lead's custody ACK on SCA-6365 covers enablement (comment
`01a23bd6-3c99-74cb-ae14-0cfc15c41cd8`).

## Kill switch

Set `CAPTURE_CLOCK_PREFIX_PROBE_ENABLED=false` on those four services, regenerate
`deploy/runtime_env.yaml` and ship it as a config change. That restores the
per-scope BatchGet with no code change.

## Must stay clean

Each of these stays at its pre-change rate. If one moves, set the switch to false.

- `omi_sync_future_capture_recovery_total`, by outcome.
- `omi_firestore_billed_reads_by_caller_total{caller="database.sync_capture_clock:retained_offsets",kind="lookup"}`,
  which counts anchors found.
- The 503 `FutureCaptureRetry` rate on the sync upload route.

## Readback

The Firestore lane owns the readback, after the change is serving. Compare 24 h
before and after on
`sum by (kind) (increase(omi_firestore_billed_reads_by_caller_total{caller="database.sync_capture_clock:retained_offsets"}[24h]))`.

Done when total billed reads for the caller, `query` included, are more than 80%
lower and the metrics above are unchanged. SCA-6365 owns the baseline figure.
