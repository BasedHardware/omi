# CV1 GATT allocation map (3.0.23 candidate)

The `19B100xx` UUID suffix is `-E8F2-537E-4F6C-D104768A1214`.
Each characteristic has one owner and one wire layout in every mode.

## Normal-mode order

Zephyr owns the static services, including DIS, SMP and configured BAS. Dynamic
application services register in this order for `omi.conf`: button, button
events, haptic, audio, settings, features, time sync, storage, diagnostics. Optional accelerometer
and speaker services retain their existing conditional registration sites.
Every characteristic expands to a declaration followed by its value; CCC entries
below follow their owning value. Relative to fielded 3.0.21, which has no
diagnostics service and registers storage last, existing attributes keep their
relative order. Backlog settings additions follow the original charging CCC, and
diagnostics registers once, after storage. That is a change from the unreleased
07f3866 candidate, which placed diagnostics before storage. Absolute handles can
change; discover by UUID.

| Service | Characteristic / descriptor order |
| --- | --- |
| Button `23BA7924-0000-1000-7450-346EAC492E92` | `23BA7925` with same suffix, CCC |
| Button events `23BA7927-0000-1000-7450-346EAC492E92` | `23BA7928` with same suffix, CCC |
| Haptic `CAB1AB95-2EA5-4F4D-BB56-874B72CFC984` | `CAB1AB96` with same suffix |
| Audio `19B10000` | Data `01`, CCC; codec `02`; optional speaker `03`, CCC |
| Settings `19B10010` | Dim ratio `11`; mic gain `12`; charging `13`, CCC; capture mute `15`; power control `16`; device name `14`; power-off hold `18` |
| Features `19B10020` | Bitmask `21` |
| Time sync `19B10030` | Write `31`; read `32` |
| Storage `30295780-4301-EABD-2904-2849ADFEAE43` | `30295781`, CCC; `30295782`, CCC (same suffix) |
| Diagnostics `19B10040` | Device telemetry `41`; recovery state `42`; loader identity `43`; all read-only, no CCC |

Append-only telemetry remains at `19B10041` (25-byte base plus the optional
battery, connection and temperature tails described below), including its coherent
per-connection long-read cache and single-ATT-bearer requirement. A new offset-zero
read refreshes that snapshot. The safe-mode release also claimed `41` for an
incompatible 16-byte format. This candidate moves that recovery prefix to
`19B10042`, appended after telemetry in the same service. Recovery readers written
for 3.0.22 must discover `42` on 3.0.23; never decode `41` as recovery state.

## SAFE subset

SAFE registers only `19B10040` with recovery characteristic `19B10042` and loader identity `19B10043`, plus
Zephyr's static services (DIS, SMP, configured BAS). Device telemetry `41` and all
other application services, capture callbacks and workers are absent. A minimal
connection callback invalidates only the recovery read cache. This avoids normal
telemetry claiming initialized capture/battery/storage state. SAFE advertises the
hardware-derived default `Omi XXXX` and publishes the full hardware ID in DIS.
It skips loading application settings, identities and bonds. Normal mode uses
the same default when no persisted name is present. Both advertise the existing
audio-service UUID, which alone does not establish capture availability.

## Device telemetry (`19B10041`)

Append-only version 1, little endian: 25-byte base, optional battery tail through
byte 29, connection tail through byte 37, temperature tail through byte 43,
and controller TX power through byte 44 (45 bytes total). Readers accept the
base and ignore trailing fields they do not understand. Normal offset reads use a
per-connection snapshot, refreshed at offset zero; split reads stay coherent.

| Offset | Size | Meaning |
| --- | --- | --- |
| 0 | 1 | Format version: 1 |
| 1 | 4 | Zephyr reset-cause flags, captured before early raw-register clearing |
| 5 | 4 | Uptime seconds |
| 9 | 2 | Uncorrected battery ADC millivolts; `0xffff` unavailable |
| 11 | 1 | Active charger output (/CHG low = 1); `0xff` unavailable |
| 12 | 1 | Reserved zero |
| 13 | 4 | Microphone overrun count |
| 17 | 4 | BLE TX drop count |
| 21 | 4 | Storage error count |
| 25 | 2 | Optional last-off-charger mV; `0xffff` unavailable |
| 27 | 2 | Optional charge-pin edges; `0xffff` unavailable |
| 29 | 1 | Optional frozen SOC boolean; `0xff` unavailable |
| 30 | 2 | Negotiated connection interval, 1.25 ms units; `0xffff` unavailable |
| 32 | 2 | Negotiated peripheral latency, connection events; `0xffff` unavailable |
| 34 | 2 | Negotiated supervision timeout, 10 ms units; `0xffff` unavailable |
| 36 | 1 | TX PHY: 1 = 1M, 2 = 2M, 4 = Coded; `0xff` unavailable |
| 37 | 1 | RX PHY, same encoding as TX |
| 38 | 2 | IMU die temperature, signed LE16 in 0.1 °C, unavailable `0x8000` |
| 40 | 2 | Maximum valid IMU die temperature this boot, same encoding |
| 42 | 1 | nRF5340 die temperature, signed int8 in °C, unavailable `0x80` |
| 43 | 1 | Maximum valid nRF5340 die temperature this boot, same encoding |
| 44 | 1 | Current connection TX power, signed int8 dBm from cpunet, unavailable `0x80` |

Read byte 44 only at length ≥45. The background sampler polls HCI Read
Transmit Power Level every 10 s. Reconnect clears the sample. This is the
controller level, without antenna or enclosure losses.

Decode the temperature tail only with at least 44 bytes. All four fields use
two's complement. Normal mode samples after transport startup and then roughly
every 10 seconds, independent of connections and reads. Until the first valid
sample each field is unavailable. A failed conversion or unsupported controller
command clears only that sensor's current reading. Each maximum persists across
disconnects and resets on reboot. Peaks between samples can be missed.

With both motion sensors normally off, the LSM6DS3TR-C requires a brief
accelerometer conversion window ([ST AN5130, p. 96](https://www.st.com/resource/en/application_note/dm00472670-lsm6ds3trc-alwayson-3d-accelerometer-and-3d-gyroscope-stmicroelectronics.pdf#page=96)).
The nRF5340 reading uses the optional controller command `0xfc0b`. Neither
reading measures shell, battery or dock temperature. These are uncalibrated
diagnostics only and trigger no thermal action.

The Settings charging byte and diagnostic charging byte report the active charger
pin. A powered dock can read 0 after termination. BAS can then report 100 once
VIN, released /CHG and near-regulation cell voltage agree. The critical cutoff
and diagnostic mV use measured terminal voltage before display compensation.

Reset cause defaults to `0xffffffff` if unavailable. Counters start at zero.
The current firmware leaves bytes 25–29 unavailable, preserving their existing
app meanings. Connection fields come from `bt_conn_get_info` for the reading
connection, including its initial PHY before any PHY-update callback. They are
unavailable if the link cannot be queried or is no longer connected. Apps export
these raw units as `conn_interval`, `conn_latency`, `conn_timeout`, `tx_phy`, and
`rx_phy`, omitting unavailable values and incomplete connection tails.

The explicit preferred request remains interval 6–12 (7.5–15 ms), latency 0,
with timeout 600 (6 s). It satisfies the timeout inequality:
15 ms × (0 + 1) × 3 = 45 ms < 6000 ms and timeout ≤ 6 s
([Apple QA1931](https://developer.apple.com/library/archive/qa/qa1931/)).
This does not claim compliance with Apple's separate interval recommendations;
the existing interval range is unchanged for audio/backlog throughput. Explicit
requests are limited to three API calls per connection, counting the initial
request and failures; good intervals do not replenish the budget. Callbacks never
sleep while re-requesting. A reconnect starts a fresh budget. Zephyr's automatic
GAP parameter procedure is separate from this explicit budget.

This change rides the **next firmware release**; it does not change the firmware
version or release an image. Actual granted parameters and weak-signal outcomes
still require device verification after that release. A 6 s timeout can delay
detection of a truly lost link relative to 4 s.

## Recovery state (`19B10042`)

96 bytes, version 2, little endian. The original 16-byte prefix keeps its
field offsets and meaning; only its format-version byte changes. Version 1
readers must recognize version 2 before parsing the prefix. New readers accept
both lengths/versions. Offset reads use a per-connection snapshot, refreshed
on an offset-zero read and invalidated at disconnect/reconnect. `19B10041`
retains its version 1 base layout, extended with the optional tails described above.

| Offset | Size | Meaning |
| --- | --- | --- |
| 0 | 1 | Format version: 2 |
| 1 | 1 | Currently running safe mode (0/1) |
| 2 | 1 | Next-boot latch set (0/1); clears on completed DFU |
| 3 | 1 | Cached persistent bootstate: 0 unknown, 1 SAFE, 2 GOOD, 3 TRIAL |
| 4 | 4 | Retained boot attempt count; clears after healthy self-test/DFU |
| 8 | 4 | Raw Nordic RESETREAS captured before clear |
| 12 | 4 | Latch reason: 0 none, 1 crash loop, 2 held button, 3 simulation |

The appended 80-byte boot record is also the `omi/boot_telemetry` settings value:

| Offset | Size | Meaning |
| --- | --- | --- |
| 16 | 1 | Boot-record encoding version: 1 |
| 17 | 1 | Flags: bit 0 current record valid; bit 1 boot selected SAFE; bit 2 current header version valid; bit 3 previous header version valid; bit 4 previous identity valid |
| 18 | 1 | This boot's update outcome: 0 unknown/first observation, 1 unchanged, 2 updated, 3 not installed |
| 19 | 1 | Completed app upload was marked pending in the previous saved boot (0/1) |
| 20 | 4 | Cumulative boot count, saturating at `0xffffffff` |
| 24 | 4 | Raw Nordic RESETREAS for this boot (captured before clear) |
| 28 | 4 | Last fatal signal: 0 none observed, 1 observed; existing retained fatal indication, not a Zephyr fatal reason code |
| 32 | 4 | Why this boot selected SAFE: 0 none, 1 crash loop, 2 held button, 3 simulation |
| 36 | 4 | Cumulative NOR read-check failures, saturating |
| 40 | 4 | Cumulative SD init failures, saturating |
| 44 | 16 | Running DIS firmware string, NUL-terminated and zero-padded |
| 60 | 8 | Running MCUboot header version: major U8, minor U8, revision LE16, build LE32 |
| 68 | 16 | Previous saved boot's firmware string |
| 84 | 8 | Previous saved boot's MCUboot header version, same encoding |
| 92 | 1 | Completed app upload marked pending during this boot (0/1) |
| 93 | 3 | Reserved zero |

The boot fields describe entry, even if DFU later clears the live latch in the
prefix. Identity is read only from the internal primary slot with
`boot_read_bank_header()`. A changed firmware string or valid header version
means updated (including downgrade). Equal identities mean unchanged, or not
installed when the previous boot marked an upload pending. With equal strings
and a missing header, outcome is unknown. Rebuilds sharing both identities
cannot be distinguished without a hash; an identical reinstallation therefore
also reports not installed when pending. No cryptographic verification claim
is made by this comparison. Native simulation has no image header.

Pending means the existing image-0 `DFU_PENDING` completion callback accepted
an app-slot upload. It does not prove a MCUboot swap/trailer was armed. No extra
NOR/trailer query is issued. Interrupted uploads never mark completion.

Normal mode opens this isolated key before deferred devices; SAFE opens it only
after advertising, without app/bond loading. Boot records are saved once on open,
and once on the first completed upload per boot. Normal mode checkpoints dirty
health counters at most every ten minutes; failed writes use the same throttle.
SAFE captures its initial SD/NOR checks in its boot write and does not poll NVS.
Increment/read callbacks never write flash. Each failed SD init stage/attempt
counts (including each normal SD retry), not each failed mount. NOR checks count
slot-open/read errors or unequal repeated 32-byte slot reads, plus optional
flash-shell read/ID errors. `spi_flash.c` has no production verify/read-back path;
SD ring errors remain in `19B10041`'s existing volatile storage-error count.

A CRC-protected retained guard skips telemetry backend access on subsequent
warm SAFE boots if an earlier telemetry open hung. Telemetry also skips backend
access while interrupted-DFU resolution is outstanding, preserving its bypass boots. The live boot record remains
readable with previous-identity flags clear; durable counters may then be
unavailable. A returning backend error permits another attempt on a later boot.
Counters since the last checkpoint can be lost on power loss/reset. Cumulative
boots/fatal history survive CRC-valid warm resets (including pre-settings
crashes) and merge with NVS on open; cold/invalid RAM loses any uncheckpointed
history. Without an accessible settings backend, cold-power persistence is not
guaranteed. These are diagnostic records, not a transaction journal.

No phone repair UI is implemented here. Consumers must check UUID, version and
payload size. See [safe mode](safe-mode.md) for lifecycle, test plan and limits.

## Allocations and reserved claims

Device name `14` uses feature bit 9; capture mute `15` uses bit 10; power control
`16` uses bit 11. Device-name duplicates #14289, #23938 and #13704 must converge;
#10604 cannot reuse these slots. #20483 contributes battery behavior, with no
additional diagnostics characteristic. Button events `23BA7927`/`23BA7928` and
power-off hold `18` use bit 13 (`OMI_FEATURE_BUTTON_EVENTS`). They avoid values
claimed by open PRs: bit 12 (#19307, #26757, #27120), `23BA7926` (#19307,
#13185) and settings `17` (#27120).

Power control byte 0 resumes capture, 1 queues orderly power-off, and 2 pauses
through the persistent mute owner used by `15`. Disconnect and hardware AAD wake
do not clear pause. Sampling may continue while paused; TX and offline storage
stay gated. Pending shutdown reads as 1 and rejects pause/resume writes. Shutdown
uses a dedicated thread after a 50 ms grace period; the write ACK promises queued
shutdown, not completed shutdown.

`19B10004` remains reserved for the unselected connected-retention alternative
#20838; the selected #20450 custody implementation adds no UUID. `19B10005` and
`06` belong to image characteristics. The app also uses `19B10010`–`12` for
omiGlass OTA; do not reuse image slots on CV1. Future additions must allocate a
free UUID here and append attributes after existing members.

## Installed bootloader identity (`19B10043`, candidate)

Read-only characteristic appended to diagnostics service `19B10040` in NORMAL
and SAFE. Fixed 44-byte value, immutable for the current boot, prepared before
BLE registration; ATT offsets do not initiate flash reads or reset the device.
No write command, caller-selected range or raw-memory export exists.

| Offset | Size | Meaning |
|---|---|---|
| 0 | 1 | Schema 1 |
| 1 | 1 | Status: 0 unsupported, 1 measured, 2 unsafe/unreadable, 3 read/hash error, 4 not ready |
| 2 | 1 | Algorithm 1 = SHA-256 |
| 3 | 1 | Reserved zero |
| 4 | 4 | LE start address, exactly zero |
| 8 | 4 | LE byte length, exactly 65536 |
| 12 | 32 | Digest of actual installed bytes, all zero unless status 1 |

The nRF5340 APP adapter first requires every covered SPU region to permit reads,
be locked and disallow writes. Unsupported targets return status 0. No protection
register is changed. Failure is unknown eligibility, not proof of a bad loader.
Clients must validate schema, algorithm, reserved byte, range and status before
using a digest, bind it to the same device, and compare full digests against the
release policy. This is diagnostic self-report, not cryptographic attestation.
It identifies devices that can install this firmware; it cannot reach or rescue
unchanged stock-.21-loader devices blocked from OTA. Application version strings,
SMP bootloader mode and application slot hashes remain different concepts.

Target build and physical read-permission/hash comparison remain required before
this candidate is considered jig-ready. Approved-loader hashes and qualification
policy remain in `../bootloader/cv1-bootloader-policy.json`.


## Button end checkpoint (`23BA7925`)

Reads and ordinary gesture notifications contain two little-endian int32 words.
A double-tap notification starts with the original words (2, 0) and appends a
little-endian uint32. Its value is 0x10000 OR the 16-bit packet index of the
last fragment of the Opus frame being captured at recognition. Zero means
there is no usable live marker (including mute, no audio subscription, or a
dropped target frame). Older firmware sends eight bytes for double tap.

CV1 captures 320 stereo samples per channel in each DMA block. The PDM STARTED
interrupt identifies the active block even when completed blocks await the mic
thread. Its ordinal follows the mono frame through the PCM and encoded queues.
The sender resolves the index after successful submission, including across
16-bit wrap. A stalled frame falls back to zero after two seconds. A transient
notification failure retries the same payload on the original connection up
to three times at 100-ms intervals.

## Button events (`23BA7928`) and power-off hold (`19B10018`)

Both leave `23BA7925` and the button service exactly as before, so released apps
and SDKs see no change. Button events is its own service so that no attribute
index in the button service moves. Bit 13 in the features bitmask reports both.

`23BA7928` is notify-only, with its own CCC. Each notification is 8 bytes, little
endian:

| Offset | Size | Meaning |
| --- | --- | --- |
| 0 | 1 | Event: 4 press, 5 release, 6 power-off pending |
| 1 | 1 | Reserved, 0 |
| 2 | 2 | Sequence: counts every event generated since boot, delivered or not |
| 4 | 4 | `k_uptime_get_32()` at the event, ms |

4 and 5 are the button's press and release edges, taken from the same 40 ms
samples as the tap and hold gestures. A bounce shorter than one sample period
can delay an edge by one sample but cannot add an edge pair. A press held since
boot gets no events. 6 means a button hold has requested power-off: it is sent
once, before the shutdown request, cannot be cancelled and is never followed by
5. Nothing is sent without a connection or a subscribed CCC. Transient notify
errors (-ENOMEM, -EAGAIN, -ENOBUFS, -EBUSY) are retried for up to 4 ms for 4/5
and up to 20 ms for 6; the power-off thread reaches `transport_off()` about
1.3 s later. A sequence gap means events were lost. These events stay on BLE;
button webhooks still carry only single, double and long tap.

What a subscribed app sees on each characteristic (`23BA7925` is the same as on
`main`):

| Gesture | `23BA7928` | `23BA7925` |
| --- | --- | --- |
| Single tap | 4, 5 | 1, after the double-tap window |
| Double tap | 4, 5, 4, 5 | 2 |
| Hold of 300 ms or more, released before the power-off hold | 4, 5 | 5 |
| Hold to power-off | 4, 6 | nothing |

The attributes use the same link policy as the rest of the firmware: plain
permissions on `main`, and with `ble_perm.h` and `transport_link_secure()`
present, encrypted permissions and notifications only on an admitted link
(`omi_gatt_perm.h`).

`19B10018` is read/write: a little-endian uint16, the hold in milliseconds that
powers the pendant off. Default 3000. `0` disables it; otherwise 2000–9000.
Writes must be exactly 2 bytes at offset 0. Other values return Value Not
Allowed; a failed save returns Unlikely Error and keeps the old value. The value
persists in settings (`omi/power_off_hold_ms`) across reboots, unpairing and app
removal; an unreadable or out-of-range record reads as 3000. A press keeps the
hold that was set when it started. A 10 s hold always powers off, whatever the
setting. When the hold is longer than 3 s or disabled, a press that reaches 3 s
gives one short haptic tick.
