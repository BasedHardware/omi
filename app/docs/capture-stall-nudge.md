# Capture stall nudge

New payers can wait weeks before their first conversations appear. Most of that wait is a capture
stall that was visible in the app's own state long before anyone asked for help: kept audio sitting on
the phone or still on the Omi, with nothing moving it. SCA-6567 names that stall in the app while it
is still fixable, with the one action that fixes it.

Everything here is derived on the device from the sync backlog snapshot the app already builds
(SCA-4753). There is no new event, request, timer, wakeup, poll, BLE read or Firestore operation.

## Conditions

A stall is **audio waiting to move and not moving for six hours**. Both conditions are read from one
observation: the upload-eligible phone queue (`SyncProvider._isUploadStallCandidate`), its kept-audio
seconds, whether the phone has a network path, and `missingWalsOnDevice`.

| | A. Phone queue | B. Capture device |
|---|---|---|
| Audio waiting | at least 10 minutes on the phone (`WalStorage.disk`) | at least 30 minutes still on the device |
| Needs | a network path | the capture device connected |
| Floor | 6 hours with no forward progress | 6 hours with no forward progress |
| Forward progress | a row's status or retry count changed, a row left, an upload completed | a row's seconds shrank or its `storageOffset` advanced, a row left |

One declaration at a time: the capture device leads the phone queue, because audio that has not come
off the Omi is the earlier problem. The monitor exposes it as `CaptureWedgeMonitor.captureStall` in the
`live` variant only.

Each queue keeps a progress clock: the last observed rows and when progress was last seen. The clock
and the open declarations are stored under `capture_stall_state` and survive a process restart, so a
stall declared before a restart is not declared again.

## When it is evaluated

Only from state the app already holds, on events that already run:

- every WAL refresh in the sync cycle (`SyncProvider._refreshWals`), which is where the SCA-4753
  backlog snapshot is built;
- a capture device connecting or disconnecting (`DeviceProvider`), re-read against the last snapshot.

A pendant that drops out ends condition B at once: audio on a disconnected device is safe there and is
not a stall. One that returns owes the full floor again. The first evaluation of a process only
re-baselines: time with no observation at all is not evidence.

## Flag: `capture-stall-nudge-v1`

One multivariate flag, read from the store already on the device (`CaptureStallNudgePolicy`). No
request is made for it; the snapshot refreshes on the paths that already exist (launch gates, the
sign-in `reloadFeatureFlags`, `MobileBatchUploadHoldGate.refresh`).

| Flag store | Variant | Rows | Day record |
|---|---|---|---|
| rule active, install admitted to `live` | `live` | Home and Activity | `live` |
| rule active, install admitted to `shadow` | `shadow` | none | `shadow` |
| rule active, install not admitted to any variant | `shadow` | none | `shadow` |
| rule active for `off` at 100% | `off` | none, today's behaviour | none |
| no rule, or the store has no answer | `live` (default on) | Home and Activity | `unresolved` |

- **Kill switch:** a rule with the `off` variant at 100%. The monitor drops the clock and any open
  declaration once and returns to today's behaviour. The next evaluations only confirm it.
- **Not admitted:** the store holds one variant per key, so an install the rule does not admit is the
  non-live remainder of a ramp and stays in `shadow`.
- **Default on:** with no rule at all the nudge is live, and the install-day reports
  `capture_stall_variant = unresolved`, which keeps it out of the shadow read.
- **Unreadable or failed read:** the last variant the store answered in this identity applies. A
  never-resolved install stays on the default.
- **Analytics consent off:** the flag store is not read, so the default `live` applies and the
  install-day is recorded `unresolved`. No PostHog event is sent without consent, so such a day
  reports nothing either way.

The flag is deliberately not listed in `scripts/check_feature_flag_registry.py`: that registry scans
`app/lib/services/experiments/`, and this flag follows `mobile-capture-recovery-v1`, which is read
where it is used and is not registered either.

## Daily report

Five properties on the existing `Mobile Device Health Daily` event, read from a per-install, per-day
record (`CaptureStallDayRecord`, stored as `capture_stall_day_YYYY-MM-DD`, pruned after 8 days). The
record holds booleans, times and closed enum names only: no recording ids, no audio, no user content.

| Property | Values | Meaning |
|---|---|---|
| `capture_stall_variant` | `live`, `shadow`, `off`, `unresolved` | The last variant that evaluated that day |
| `capture_stall_fired` | `true`, `false` | A condition was declared that day |
| `capture_stall_shown` | `true`, `false` | The Home row reached a frame that day, in `live` only |
| `capture_stall_kind` | `phone`, `device`, `both`, `none` | Which queue stalled |
| `capture_stall_cleared_24h` | `true`, `false`, absent | Every stall that day cleared within 24 hours; `false` if any was still holding at 24 hours or cleared after; absent when it was not observed |

A day is measured only when its record exists under the current identity. A day with no record (before
this build, another identity) carries none of the five properties and is never read as "no stall".

The properties are untyped on purpose. The event registry allows one row per event name, and a second
row for `Mobile Device Health Daily` is rejected, so they follow the event's existing untyped
properties. `posthog.json` is unchanged: no new event, so no added spend.

## What the reader sees

In Home's prompt slot, in this order: payment issue, capture stall, firmware, voice profile, free
minutes, Review. One prompt at a time.

| Stall | Title | Message | Action |
|---|---|---|---|
| Phone queue | Recordings aren't uploading | {minutes} min are waiting on your phone and haven't moved for 6 h. | **Fix** opens Offline Sync's phone-local details |
| Capture device | Audio is stuck on your Omi | {minutes} min haven't come off your Omi for 6 h. | **Retry** runs the monitor's existing transfer retry |

Minutes round down. The row waits while capture is live, a conversation is being finished, a
recording is held, or a live conversation is open. Pendant audio waiting to sync hides the phone row
only.

Activity lists the same stall under Needs attention with the same action, and the bell's warning dot
lights until Activity shows the row.

## Known limits

- **Lower bound for A.** Only upload-eligible rows count. Retry-exhausted WALs, local-only audio and
  anything held for the user are not in the phone queue, so a backlog made of those reads shorter than
  it is.
- **Progress is coarse.** A snapshot that persists as empty counts as progress, so a queue that flaps
  or a pendant that reconnects restarts the six-hour clock.
- **64 tracked rows per queue.** A longer queue still advances the clock through upload completions
  and through the rows it does track.
- **Late emission under-counts.** A day recorded while detection was off or before this build
  contributes nothing, and is not a "no stall" day.

## Where

- `app/lib/services/capture/capture_stall_detector.dart`: conditions, progress clock, day record, flag policy.
- `app/lib/utils/analytics/capture_stall_day_record.dart`: the day record and its event properties.
- `app/lib/services/capture/capture_wedge_monitor.dart`: `observeCaptureStall`, the declaration, the connection re-read.
- `app/lib/providers/sync_provider.dart`, `app/lib/providers/device_provider.dart`: where observations come from.
- `app/lib/pages/home/widgets/capture_stall_row.dart`, `app/lib/pages/activity/needs_attention_section.dart`: the rows.
