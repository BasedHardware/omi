# Phone-sync harness

Replays days of phone sync in minutes on a laptop, so an app policy or server answer can be changed and measured
before it ships (SCA-5807). It runs the **real** upload state machine (`LocalWalSyncImpl`, `SyncUploadGate`,
`SyncRateLimiter`, `nextSyncUploadBatch`, recording deferrals and per-recording share) against real temp WAL files,
on a **virtual clock** injected through the constructors (`now`, `sleep`, gate `clock`, `withClock`). These parts are
modeled:

| Part | Model |
| --- | --- |
| Pendant ring | Speech accrues in the ring and drains oldest first at `drain_speed` (3.6x real time) while the pendant is connected, the app is alive and the ring is not stalled. `drain_blocked_by_upload` reproduces builds before SCA-4532. |
| Record lane | A `copy` segment spoken while the app is alive is written to the phone at speech end as a copy of audio the server's record already heard. |
| iOS lifecycle | Sync passes run every `tick_s` only inside `app_alive` spans. Each pass first pays `preamble_s_per_wal` per WAL. |
| Server | `strict`: copies get the record-capture 503 unless a byte match succeeds (`strict_cover_p` per attempt after the record closes). `settle`: closed-record copies get the covered 200 (`settle_cover_fraction`) or a held 202. Sync-only audio gets a 202 job and arrives `stt_delay_s` later. |

No socket, account or production data is touched. Reports are numbers only.

## Run

```bash
# Smoke scenarios (run in CI with the rest of app/test):
flutter test test/harness/phone_sync/phone_sync_harness_test.dart

# Replay a scenario for every arm it lists:
PHONE_SYNC_SCENARIO=path/to/scenario.json PHONE_SYNC_REPORT=out.json \
  flutter test --plain-name replay test/harness/phone_sync/phone_sync_harness_test.dart
```

Add `PHONE_SYNC_PER_RECORDING=1` to include per-recording lags. Keep any scenario built from a real account's data
under a private 0700 directory, never in the repository.

## Against the real server

`real_server_test.dart` drives the same upload code against the real API instead of the model above. It skips
without a server: start it with `backend/testing/phone_upload_stack/run.sh` (see the README there).
`real_server_explore.dart` is a sweep for finding new stuck states. It is not part of CI.
`invariants.dart` holds what the sweep checks, and `invariants_test.dart` proves that each check can fail.

## Scenario format

Epoch seconds throughout. See `example_scenario.json`.

```json
{
  "start": 1795000000, "end": 1795086400,
  "speech": [{"start": 1795000100, "end": 1795000400, "copy": true}],
  "pendant_connected": [[1795000000, 1795030000]],
  "app_alive": [[1795000000, 1795030000]],
  "ring_stalled": [],
  "seed_backlog_wals": 1000,
  "arms": [{"name": "today", "arm": "strict", "strict_cover_p": 0.3},
           {"name": "phase2", "arm": "settle"}]
}
```

An arm may override any scenario key (`seed_backlog_wals`, `refusal_retry_probe`, `drain_blocked_by_upload`, ...)
as well as the server keys (`arm`, `record_close_s`, `strict_cover_p`, `settle_cover_fraction`, `wait_s`,
`stt_delay_s`).

## Output

`recordings`, `arrived`, `late_over_5m`, `lag_p50_min`, `lag_p75_min`, `lag_p90_min`, `requests`, `refused`,
`accepted`, `bytes_uploaded`, `passes`, `radio_seconds` (battery proxy: time spent sending) and `peak_pending_wals`.
Lag is the time from speech end to the server accepting the WAL that holds it, plus `stt_delay_s` for sync-only
audio.

## Calibration (2026-11-30)

Replaying one owner's 2026-11-25 to 11-29 recordings (n=226, production p50 25.4 min, p90 315 min) with
`strict_cover_p` 0.3, 5,700 seeded WALs, full-body retries and `drain_blocked_by_upload`: p50 21.8 min and p90 336 min
overall. Copies come out at p50 7.4 / p90 66.5 min (production 6.2 / 57.9) and pendant-away audio at 44.9 / 132
(64.3 / 157). Known gaps:
- Pendant-connected sync-only audio arrives too early (p50 4.4 vs 13 min).
- Liveness overnight comes partly from server admission times, because iOS logged no sessions while it kept the app
  alive. Results for the server-queue and 11-25 evening groups depend on that input and on a single stall window.
