# Battery measurement (SCA-7048)

Three tiers, one schema (`omi.power_summary/v1`). Use Tier 1 to iterate on a
change, Tier 2 to accept it on hardware, Tier 3 to watch it in the field.

| Tier | Tool | Ground truth | Needs |
|---|---|---|---|
| 1 Proxy | `power_proxy.sh score/compare` | none: fixed model (`power-proxy/v1`) | traces/counters, no device |
| 2 Hardware | `power_device_run.py` | Pixel ODPM rails, coulomb counter, xctrace Power Profiler | unplugged DEV phone |
| 3 Field | `Phone Battery Sample` `interval_*`, `MetricKit Daily Power` | OS counters per install | consenting users |

## Tier 1: power proxy

The scorer turns five physical budgets into a deterministic `estimated_mw`:

| Budget | Inputs | Coefficient (`MODEL`) |
|---|---|---|
| radio | transmission timestamps → RRC radio-tail duty cycle, bursts, packets/min, TX/RX bytes/min | `radio_active_mw` × duty, `radio_tail_seconds` 12 |
| cpu | `/proc/<pid>/stat`, `proc_pid_rusage` JSON or `batterystats --checkin` deltas; wakeups | `cpu_core_mw`, `cpu_wakeup_mj` |
| ble | bridge crossings/s, RSSI reads/min | `ble_crossing_mj`, `ble_rssi_read_mj` |
| disk | `/proc/<pid>/io` `write_bytes` or `ri_diskio_byteswritten` | `disk_mj_per_mb` |
| wake | wake lock, foreground service, `AVAudioSession` active fractions | `wakelock_mw`, `fgs_mw`, `audio_session_mw` |

The radio model merges each transmission `[t, t + duration + tail]` into
disjoint spans clipped to the run window: one span is one promotion to
CONNECTED. Twenty 100-byte requests 30 s apart keep the modem on ~40% of the
time; one 2 KB batch keeps it on 2%. This is the budget batching changes move.

The coefficients are a model, not a measurement. They rank changes; they do
not predict hours of battery. Edit them only with a `MODEL_VERSION` bump, which
makes old and new summaries incomparable on purpose.

```bash
# Record traffic through the loopback-only relay (refuses non-loopback hosts).
bash app/tool/perf/power_proxy.sh proxy --listen-port 18080 --upstream 127.0.0.1:8080 \
  --log /Volumes/Ephemeral/scratch/power/a1.jsonl --duration 600
# Score a run bundle (counters + optional event log).
bash app/tool/perf/power_proxy.sh score bundle.json --event-log a1.jsonl --out runs/a1
# Compare batches: exit 0 pass, 1 regression/inconclusive, 2 invalid input.
bash app/tool/perf/power_proxy.sh compare --before runs/a1 runs/a2 --after runs/b1 runs/b2 --out cmp.json
```

Bundle shape (all counters are start/end snapshots of one process):

```json
{"label": "a1", "platform": "android", "scenario": "idle-connected", "duration_s": 600,
 "network_events": [{"t": 0.0, "tx_bytes": 300, "rx_bytes": 0, "duration_s": 0.1}],
 "cpu": {"source": "proc_stat", "start": "<stat line>", "end": "<stat line>", "clk_tck": 100},
 "ble": {"bridge_crossings": 1200, "rssi_reads": 10},
 "disk": {"source": "proc_io", "start": "<io text>", "end": "<io text>"},
 "wake": {"wakelock_ms": 60000, "fgs_ms": 600000, "audio_session_ms": 0}}
```

`cpu.source` is also `rusage` (`start`/`end` rusage_info_v4 dicts and a
`timebase` `[numer, denom]`), `batterystats_checkin` (`start`/`end` text and
`package`), or `totals`. A counter that goes backwards means the process
restarted; the scorer refuses the run rather than inventing a delta.

`compare` mirrors `compare.py`: it refuses incomparable evidence (schema,
model, tier, platform, scenario, headline unit, durations > 5% apart,
diagnostic receipts, too few runs). The verdict is `regression` or
`improvement` past `--max-regression-percent` (5), `neutral` within it, and
`inconclusive` when either arm's coefficient of variation exceeds
`--max-cv-percent` (10). Per-budget component deltas show which budget moved.

## Tier 2: hardware ground truth

The README rules apply: DEV bundle only, never install/uninstall/clear/
force-stop (`--keep-app-running` is mandatory and every command passes
`guard_argv` before spawning), and admission fails closed. `guard_argv` refuses
interpreters and command wrappers (`sh`, `bash`, `env`, `python3`, `xargs`,
`nice`, ...) anywhere in a command and scans the whole command text for
destructive operations and production IDs, so quoting cannot hide them.
`--prepare-a/-b` must be a direct `adb` or `xcrun` invocation. Open the DEV app and
hold the scenario yourself; the runner never launches or stops it, and rejects
a trial whose app PID changed.

A charging phone measures the charger. Android rejects any `AC`/`USB`/
`Wireless`/`Dock` powered state at the start or end of a trial and requires a
Wi-Fi ADB serial. iOS rejects a `wired` devicectl transport and, because
MagSafe/Qi charge over any transport, also reads `BatteryIsCharging` and
`ExternalConnected` from `ideviceinfo -q com.apple.mobile.battery` (install
libimobiledevice) before and after each trace; a charging or unreadable state
fails closed. With `--allow-charging-diagnostic` such trials run but every
summary and the receipt are `diagnostic_only: true` with a
`qualification_failure`, never `qualified_baseline`, and `compare` refuses them.
A trial is also unqualified (`no_hardware_headline`) when neither ODPM nor the
coulomb counter (Android) or a Power Profiler impact column (iOS) produced a
measurement; `compare` never substitutes the proxy estimate for device evidence.

```bash
# Android Pixel (ODPM) over Wi-Fi ADB, unplugged: A/B/A/B, 10 min each.
python3 -I app/tool/perf/power_device_run.py --platform android --device 192.168.1.20:5555 \
  --scenario idle-connected --seconds 600 --order ABAB --keep-app-running \
  --prepare-a 'adb -s 192.168.1.20:5555 shell setprop debug.omi.variant a' \
  --prepare-b 'adb -s 192.168.1.20:5555 shell setprop debug.omi.variant b' \
  --out /Volumes/Ephemeral/scratch/power/pixel-idle
# iOS over the network (Xcode wireless pairing), unplugged.
python3 -I app/tool/perf/power_device_run.py --platform ios --device <UDID> \
  --scenario idle-connected --seconds 600 --keep-app-running --out /Volumes/Ephemeral/scratch/power/iphone-idle
```

Android per trial: `dumpsys battery` (power source, voltage, charge counter
µAh), `dumpsys powerstats` before/after (ODPM rail energy µWs → `average_mw`,
device-wide), `dumpsys batterystats --checkin` deltas for the DEV uid (CPU,
partial wake locks, wakeup alarms, FGS time, mobile/Wi-Fi bytes, mobile radio
active time, attributed mAh) and `/proc/<pid>/io` through `run-as`. The
headline is ODPM average mW, else the coulomb counter. `perfetto_config()`
returns a `power.rails` trace config for deeper attribution. Batterystats is
never reset.

iOS per trial: `xcrun xctrace record --template 'Power Profiler' --attach <DEV
Runner PID>` for `--seconds` (subprocess limit `max(180, seconds + 120)`), then `xctrace export` of every power/energy/CPU/
network table. Instruments column mnemonics change between Xcode releases, so
the receipt keeps raw per-column stats and the headline (`power_impact`) is the
mean per-row sum of `*impact*` columns, overridable with `--xctrace-impact-column`.

Output: `<out>/<A1|B1|...>/power_summary.json` per trial and
`<out>/power_device_receipt.json` with the interleaved A/B comparison. Feed the
receipt to `power_proxy.sh compare` to compare against another batch.

## Tier 3: field telemetry

`Phone Battery Sample` keeps its v2 schema; the additive keys exist only
when the platform reports the counter (Android today), and are non-negative
deltas or null:

| Property | Null unless |
|---|---|
| `interval_charge_uah_drop` | both endpoints known, same boot and Dart process, discharging at both endpoints, the native plug/unplug observer (`charging_coverage_known`) attached at or before the previous read and saw no charge since it (`last_charging_elapsed_ms`), no charging callback, counter did not rise |
| `interval_app_cpu_ms` | same Dart process (per-process token), counter did not decrease |
| `interval_app_tx_bytes` / `interval_app_rx_bytes` | same boot, counter did not decrease |

iOS `MetricKit Daily Power` carries MetricKit's daily window, CPU, cellular/Wi-Fi
up/down bytes, foreground/background/audio/location time and logical disk
writes. Native code keeps at most three summaries in memory; Dart drains them
on foreground resume only with consent, a settled identity and the kill switch
on, and drops any taken during an identity change. Summaries never cross a
consent or account boundary: without consent (or with the kill switch off)
native collection is off, persisted across relaunch, and the queue is empty;
the queue belongs to a persisted owner fence and is cleared on sign-out, on a
different settled identity, and on a first start that cannot prove ownership.
At most one event is emitted per 24 hours: the newest valid window, never one
at or before the last window sent.

Kill switch: preference `power_telemetry_v2_enabled` (default true). `false`
removes every `interval_*` key and stops MetricKit draining; the v2 event is unchanged.
