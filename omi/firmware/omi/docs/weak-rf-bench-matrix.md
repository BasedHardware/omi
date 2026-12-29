# CV1 weak-RF qualification

Draft only. Keep 3.0.27 on hold. Do not publish, enqueue or flash a customer
device. Use an empty bench card and synthetic numbered 20 ms frames.

## Build

From the NCS v2.9.0 shell with the workspace initialized per [BUILD.md](../BUILD.md),
set `NCS` to that workspace and run this Bash block from `omi/firmware/omi`.
On shared hosts run the block through `omi-heavy run -- bash <script>`.

```bash
set -eu
app=$PWD
out=$(mktemp -d "${TMPDIR:-/tmp}/cv1-rf.XXXXXX")
cd "$NCS"
export ZEPHYR_BASE="$NCS/zephyr"
for v in control phy-1m param-timeout-1500 param-timeout-2000 celt-24k; do
    tag=${v#param-timeout-}
    extra="$out/$v.conf"
    printf 'CONFIG_BT_DIS_FW_REV_STR="3.0.28+%s"\n' "$tag" > "$extra"
    if [[ $v != control ]]; then
        extra="$extra;$app/bench/overlay-$v.conf"
    fi
    west build -b omi/nrf5340/cpuapp "$app" --sysbuild -d "$out/$v" -p always \
        -o="-j${OMI_HEAVY_CPUS:-2}" -- -DBOARD_ROOT="$(dirname "$app")" \
        -Domi_CONF_FILE="$app/omi.conf" -Domi_EXTRA_CONF_FILE="$extra"
    grep -E 'BT_DIS_FW_REV_STR|IMGTOOL_SIGN_VERSION|PHY_UPDATE|PREFER_PHY|PARAM_UPDATE_TIMEOUT|PREF_TIMEOUT|OPUS_BITRATE' \
        "$out/$v/omi/zephyr/.config"
done
echo "$out"
```

The phone selects the clock protocol by DIS base version. Use a base above
3.0.26 for every main-derived test image, including control. 3.0.28 here is a
bench identifier only. Leave the MCUboot anti-rollback header at the checked-in
version. Verify the installed floor allows that header before any dev OTA.
Use distinct DIS tags and verify DIS after each installation. Archive commit,
resolved configs, ZIP hashes, phone/OS, board, enclosure and test order.

## Paired runs

Alternate control and one overlay at a time. Repeat on iOS and Android, holding
distance, orientation, battery voltage, audio, SD contents and phone fixed.
Use the jig for current. Record mean and peaks over equal windows after warm-up
for idle, live capture and concurrent backlog drain. Compare control with
the pre-change build for SD writes and current under healthy streaming.
The control link left only 192 bytes of unallocated application RAM. Measure
stack high-water marks for the pusher and BLE worker during concurrent sync,
repeated stalls and shutdown. Hold on overflow or inadequate stack headroom.

* **Capture** — With live persistence enabled, fade for 3 s and recover, then
  fade through the negotiated timeout and reconnect. Repeat during backlog
  drain, CCC withdrawal and mute. Compare decoded phone plus SD ordinals after
  deduplication. Require zero missing unmuted frames, no muted frames, no
  failed/ambiguous frame reclaimed, no extra healthy writes and the same 4 s
  live dirty deadline. Include a failed notify in the host replay.
* **TX power** — Read telemetry 19B10041 from offset zero at connect and after
  two 10 s samples. Compare signed byte 44 with the current-level HCI response.
  Require a fresh matching value per connection. Treat -128 or a short packet
  as unavailable. Record the network-core build and PHY.
* **Range** — Use OTA on a covered CV1 pendant. The bare jig near -100 dBm
  cannot qualify RF range. Verify bytes 36–37 both equal 1 or both equal 2
  for the intended arm. Log RSSI, distance to first gap, timeouts, recovery
  and current separately. Exclude runs where the peer chose a different PHY.
* **Parameters** — Trace first request from connection at 1500/2000 ms versus
  5000 ms. These early requests depart from the usual 5 s recommendation.
  Require phone acceptance, 45–60 ms interval, zero latency and 600 × 10 ms
  supervision in bytes 30–35. Record rejections, retries and early disconnects.
* **Codec** — Compare restricted-low-delay CELT complexity 3 at 24 versus
  32 kbps using identical speech and transcripts. Record encoded bytes, radio
  airtime, current and word error rate. Hold any regression for review.

Return to control between trials. Keep results and raw traces private. Hardware
qualification and release approval are separate gates.
