# CV1 Opus codec sweep, 2026-12-22

**Verdict: do not switch to SILK/VOIP, and do not turn on DTX. Bench-test CELT at 24 kbps instead: 1.35x fewer Opus bytes.**

The 2-4x goal is not available without losing far speech. From 12 to 24 kbps, far, quiet speech encoded with the
pendant's Opus 1.2.1 was recognised worse in SILK than in CELT, and from 16 kbps up SILK needs more CPU and stack.

Everything here ran on a host or an emulator. **Nothing here measures nRF5340 CPU time, current or battery life.**
Averages are over the four test scenes unless a scene is named.

| Setting | Opus bytes | Flash and sync bytes | BLE airtime (model) | Emulated instructions | Far-speech WER (change, 95% CI) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Today: CELT 32k, complexity 3 | 1x | 1x | 1x | 1x | 6.9% |
| **Candidate: CELT 24k, complexity 3** | **1.35x fewer** | **1.38x fewer** | **1.12x less** | **0.97x** | **7.0% (-0.7 to +0.9)** |
| CELT 16k, complexity 3 | 2.15x fewer | 2.23x fewer | 1.30x less | 0.89x | 8.5% (+0.5 to +2.8) |
| Original plan: SILK 16k, complexity 0 | 2.02x fewer | 2.10x fewer | 1.28x less | 1.40x | 12.2% (+3.4 to +7.3) |

WER is word error rate. Uncompressed audio scored 5.8% in the far scene.

## What decides it

1. **Changing only the application to VOIP silences the pendant.** `config.h` sets `CONFIG_OPUS_MODE_CELT`, which compiles
   SILK out. VOIP still selects SILK, so every packet is 2 bytes and decodes to silence. A test pins this.
2. **SILK overflows the codec stack.** It used 20,748 to 22,028 bytes from 16 kbps up; `codec_stack` is 19,000. Today's
   setting used 17,888, and CELT at complexity 5 used 19,404, so complexity 5 does not fit either.
3. **Airtime falls much less than bytes.** Each 20 ms packet has fixed radio overhead. Halving the audio cuts modelled
   airtime by about 1.3x. A larger cut needs several frames per notification, which is a wire-format change.
4. **SILK could shorten live battery life.** It adds CPU work to every frame and saves little airtime. That is an
   inference; only a current measurement settles it. CELT 24k lowers both.

## DTX

- **CELT ignores it.** The firmware disables Opus's float analysis, so DTX on and off gave identical packets for all 20
  CELT settings in all four scenes.
- **With SILK it breaks the live timeline.** DTX sends 1-byte packets. `backend/routers/listen/receiver.py` archives packets
  of 2 bytes or less with zero samples and skips decoding them. At 16 kbps that skipped 345 to 584 seconds per hour in
  three speech-heavy scenes, none in babble, and 850 in room tone.
- **Backchannels:** none of 184 isolated quiet words (-30 to -48 dBFS) lost half or more of its frames, but 42 lost at
  least one at 16 kbps, complexity 0. Without DTX no word lost a frame. This checks dropped frames, not intelligibility.
- **The gain would be small.** The T5838 already puts the microphone to sleep in silence.

## Framing and compatibility

| Consumer | CELT 24k | SILK |
| --- | --- | --- |
| Packet rate | 50 per second, unchanged | Same |
| 440-byte record (production `custody.c` packer, port of the Dart parser) | Round-trips | Round-trips |
| libopus 1.3.1 and 1.6.1 (Debian bookworm, forky and Homebrew) | Decodes | Decodes, including a CELT-to-SILK switch |
| Resync guard for firmware 3.0.20/3.0.21 (`LegacyRingFrames`) | Same first byte, `0xb8` | Would reject every frame; applies only to those two versions |
| WAL repair (`cv1_wal_repair.dart`) | Same first byte | Would call every frame foreign; limited to old rings with no ring ID |

The backend base image is `python:3.11-slim-forky`; I tested forky's stock libopus 1.6.1, not the deployed image. The
app's bundled libopus and the Dart code were read, not run, because Flutter is not installed on this host.

**Timestamps:** a record holds more audio at lower bitrates: 98 ms today, 136 ms at CELT 24k, 220 ms at CELT 16k. The
record timestamp has 1-second resolution, and the app starts each chunk from its first record's timestamp. No format
change is needed.

**App estimates get worse, though audio is unaffected.** `bt_device.dart` assumes 160 bytes per frame, so the app counts
2 frames per record. Today a record holds about 5; at 24k, about 7. Two effects:
- Backlog time shown for the pendant is about 2.5x too low today, and 3.4x too low at 24k.
- The 10-second minimum for starting a ring download is really about 25 seconds of audio today, and 34 at 24k.

This patch leaves the app alone. The better fix is to estimate from measured frame sizes, since old firmware shares the
same codec ID.

## Draft patch

- `CONFIG_OMI_CODEC_OPUS_BITRATE` (12000 to 32000) defaults to **32000**, so the default build keeps today's settings.
  Bench builds set 24000.
- `CONFIG_OMI_CODEC_OPUS_SILK` is off by default. It compiles SILK in and raises `codec_stack` to 26,000 bytes. It exists
  for the sweep and the bench. Delete it if the bench has no use for it.

There are no app or backend changes. The patch has not been built with the nRF Connect SDK.

## Hardware checklist for `Firmware Bench Owner`

Compare 32000 with 24000 on the same CV1 unit, battery, phone and audio playback.

- [ ] Both builds compile with the release toolchain; record flash and RAM use.
- [ ] `codec_stack` high-water mark after 30 minutes of speech, noise and loud clipping. Emulation left 1,112 bytes free
      with today's setting, so check the shipping build too.
- [ ] Mean and worst `opus_encode` time per 20 ms frame, live and during storage sync.
- [ ] `mic_overrun` and `ble_tx_drop` stay at the 32000 level over an hour.
- [ ] Average current: live streaming, offline recording and storage sync, at least 30 minutes each.
- [ ] Real airtime or connection-event use from a BLE sniffer, to replace the model here.
- [ ] Offline hour: record count, sync time, no lost records, correct start and end times in the app.
- [ ] Word error rate on real pendant recordings: worn, across a table, in a pocket and outdoors.
- [ ] Update from 32000 to 24000 with unsynced audio in the ring; all of it syncs and plays.
- [ ] Only if SILK is still wanted: repeat the stack, encode-time and current checks with it on.

**Stop if** real-recording WER is clearly worse than at 32000, any frame overruns, or average current rises.

## Method and limits

- **Encoder:** the firmware's fixed-point Opus 1.2.1 sources and `codec_start()` controls, without the ARM assembly.
- **Speech:** 80 LibriSpeech dev-clean utterances from 40 speakers; 623 seconds, 1,703 words with published transcripts.
  This is read English speech with synthetic rooms and noise, not pendant recordings.
- **Scenes:** clean; pendant (light reverb and room noise); far (-42 dBFS, strong reverb, noise 12 dB below speech); babble
  5 dB below speech.
- **Scoring:** wideband PESQ, STOI, and WER from Parakeet TDT 0.6B v3 through MLX. Decoder: libopus 1.6.1.
- **Uncertainty:** intervals resample utterances against today's setting, with no correction for comparing many settings. For
  CELT 24k they allow a loss of up to 0.9 points in the far scene, 0.7 in clean and 0.6 in pendant. That is no clear loss,
  not proof of equality.
- **Bytes:** `Stored` adds the 4-byte length per packet used in the capture container. `Flash` counts whole 444-byte records.
  The audio is almost all speech, so MB per hour is for active speech, not a day of wear.
- **Airtime:** a formula for one unencrypted LE 2M notification per frame and an empty reply. It ignores retries and empty
  connection events.
- **Instructions and stack:** GCC 14 `-Os` with the firmware's ARM assembly in QEMU (Cortex-M33), over a 60-second clip.
  It ignores flash wait states and cache. Encoder state was 7,180 bytes for CELT and 10,916 for SILK, which fits the
  firmware's 10,916-byte buffer.
- **Pareto:** no other setting is at least as good on Opus bytes, instructions and mean WER and better on one. By that test
  CELT 24k at complexity 1 narrowly beats complexity 3. I kept 3 because it changes only the bitrate; the gap is within noise.

Reproduce it with [tools/codec_sweep](../tools/codec_sweep/README.md).

## Full table

CELT rows cover DTX on and off, which were identical. `vs now` columns are reductions, except instructions.

| Setting | Opus MB/h | vs now | Stored vs now | Flash vs now | Airtime vs now | M33 instr. vs now | Stack B | PESQ | Far PESQ | STOI | WER clean/pendant/far/babble % | Far WER change, 95% CI | Pareto |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| CELT 12k c0 | 4.38 | 3.29x | 2.96x | 3.42x | 1.42x | 0.51x | 17888 | 2.27 | 2.47 | 0.911 | 3.1/3.9/17.5/17.3 | +8.2 to +13.3 | yes |
| CELT 12k c1 | 4.64 | 3.10x | 2.82x | 3.23x | 1.41x | 0.70x | 17888 | 2.45 | 2.70 | 0.921 | 3.2/3.1/15.3/15.3 | +6.4 to +10.4 | yes |
| CELT 12k c3 | 4.84 | 2.97x | 2.72x | 3.10x | 1.40x | 0.84x | 17888 | 2.84 | 3.14 | 0.918 | 2.7/2.9/10.2/11.5 | +1.9 to +4.8 | yes |
| CELT 12k c5 | 4.94 | 2.91x | 2.67x | 3.04x | 1.39x | 1.83x | 19404 | 3.24 | 3.41 | 0.922 | 2.5/2.8/9.6/12.1 | +1.7 to +3.8 | yes |
| CELT 16k c0 | 6.25 | 2.30x | 2.17x | 2.40x | 1.32x | 0.58x | 17888 | 2.98 | 3.23 | 0.941 | 2.9/2.5/9.6/10.8 | +1.4 to +4.0 | yes |
| CELT 16k c1 | 6.66 | 2.16x | 2.05x | 2.25x | 1.30x | 0.79x | 17888 | 3.19 | 3.43 | 0.944 | 2.8/2.5/9.1/10.5 | +1.1 to +3.5 | yes |
| CELT 16k c3 | 6.70 | 2.15x | 2.04x | 2.23x | 1.30x | 0.89x | 17888 | 3.21 | 3.43 | 0.944 | 2.6/2.6/8.5/10.6 | +0.5 to +2.8 | yes |
| CELT 16k c5 | 6.80 | 2.12x | 2.01x | 2.20x | 1.29x | 1.88x | 19404 | 3.61 | 3.69 | 0.947 | 2.5/2.3/8.6/11.1 | +0.7 to +2.8 |  |
| CELT 20k c0 | 7.98 | 1.80x | 1.74x | 1.87x | 1.24x | 0.62x | 17888 | 3.27 | 3.46 | 0.957 | 3.1/2.8/7.6/10.3 | -0.5 to +1.9 | yes |
| CELT 20k c1 | 8.51 | 1.69x | 1.64x | 1.75x | 1.21x | 0.84x | 17888 | 3.49 | 3.71 | 0.959 | 3.0/2.4/8.0/9.5 | +0.1 to +2.1 | yes |
| CELT 20k c3 | 8.56 | 1.68x | 1.63x | 1.74x | 1.21x | 0.93x | 17888 | 3.50 | 3.73 | 0.959 | 2.8/2.2/8.0/9.0 | +0.3 to +1.9 | yes |
| CELT 20k c5 | 8.66 | 1.66x | 1.61x | 1.72x | 1.21x | 1.93x | 19404 | 3.89 | 3.95 | 0.961 | 2.5/2.1/7.9/9.1 | +0.2 to +2.0 | yes |
| CELT 24k c0 | 9.95 | 1.45x | 1.42x | 1.49x | 1.15x | 0.66x | 17888 | 3.79 | 4.01 | 0.971 | 2.9/2.3/7.1/8.9 | -0.7 to +1.2 | yes |
| CELT 24k c1 | 10.62 | 1.35x | 1.33x | 1.38x | 1.13x | 0.88x | 17888 | 3.88 | 4.05 | 0.972 | 2.6/2.4/6.9/8.5 | -0.6 to +0.8 | yes |
| CELT 24k c3 | 10.67 | 1.35x | 1.33x | 1.38x | 1.12x | 0.97x | 17888 | 3.89 | 4.06 | 0.972 | 2.6/2.5/7.0/8.9 | -0.7 to +0.9 |  |
| CELT 24k c5 | 10.73 | 1.34x | 1.32x | 1.37x | 1.12x | 1.97x | 19404 | 4.15 | 4.19 | 0.973 | 2.6/2.3/7.2/8.7 | -0.5 to +1.1 |  |
| CELT 32k c0 | 13.40 | 1.07x | 1.07x | 1.08x | 1.03x | 0.70x | 17888 | 4.15 | 4.29 | 0.984 | 2.6/2.5/6.9/8.7 | -0.6 to +0.6 | yes |
| CELT 32k c1 | 14.34 | 1.00x | 1.00x | 1.00x | 1.00x | 0.90x | 17888 | 4.20 | 4.30 | 0.985 | 2.3/2.4/6.6/9.2 | -0.9 to +0.4 |  |
| CELT 32k c3 | 14.39 | 1.00x | 1.00x | 1.00x | 1.00x | 1.00x | 17888 | 4.20 | 4.30 | 0.985 | 2.4/2.2/6.9/9.4 | +0.0 to +0.0 |  |
| CELT 32k c5 | 14.46 | 1.00x | 1.00x | 1.00x | 1.00x | 1.99x | 19404 | 4.36 | 4.38 | 0.985 | 2.3/2.5/6.6/9.6 | -0.9 to +0.2 |  |
| SILK 12k c0 | 5.26 | 2.74x | 2.53x | 2.85x | 1.37x | 0.85x | 15596 | 2.90 | 2.74 | 0.919 | 3.1/2.9/16.9/15.0 | +7.8 to +12.6 |  |
| SILK 12k c0 DTX | 4.93 | 2.92x | 2.68x | 3.04x | 1.39x | 0.85x | 15596 | 2.81 | 2.54 | 0.910 | 3.1/3.1/17.3/15.0 | +8.2 to +12.8 |  |
| SILK 12k c1 | 5.15 | 2.80x | 2.58x | 2.92x | 1.38x | 0.94x | 15596 | 2.92 | 2.71 | 0.918 | 3.3/3.0/17.8/16.4 | +8.3 to +13.8 |  |
| SILK 12k c1 DTX | 4.84 | 2.98x | 2.72x | 3.09x | 1.40x | 0.94x | 15596 | 2.84 | 2.52 | 0.909 | 3.4/2.9/17.7/16.4 | +8.3 to +13.6 |  |
| SILK 12k c3 | 4.67 | 3.08x | 2.80x | 3.21x | 1.41x | 2.22x | 22028 | 2.86 | 2.39 | 0.859 | 2.9/3.7/19.3/13.4 | +9.7 to +15.0 |  |
| SILK 12k c3 DTX | 4.33 | 3.33x | 2.99x | 3.45x | 1.43x | 2.22x | 22028 | 2.79 | 2.29 | 0.850 | 2.9/3.6/20.3/13.4 | +10.6 to +16.4 | yes |
| SILK 12k c5 | 5.01 | 2.87x | 2.64x | 2.99x | 1.39x | 3.54x | 22028 | 3.22 | 2.82 | 0.890 | 2.6/3.3/16.7/13.2 | +7.2 to +12.9 |  |
| SILK 12k c5 DTX | 4.63 | 3.11x | 2.83x | 3.23x | 1.41x | 3.54x | 22028 | 3.11 | 2.63 | 0.879 | 2.5/3.5/16.9/13.2 | +7.2 to +13.2 | yes |
| SILK 16k c0 | 7.12 | 2.02x | 1.93x | 2.10x | 1.28x | 1.40x | 20748 | 3.28 | 2.94 | 0.904 | 2.6/2.8/12.2/11.6 | +3.4 to +7.3 |  |
| SILK 16k c0 DTX | 6.49 | 2.22x | 2.09x | 2.29x | 1.31x | 1.40x | 20748 | 3.16 | 2.72 | 0.892 | 2.9/2.8/13.1/11.6 | +4.3 to +8.4 |  |
| SILK 16k c1 | 6.94 | 2.07x | 1.97x | 2.15x | 1.28x | 1.53x | 22028 | 3.29 | 2.87 | 0.902 | 2.8/3.2/13.0/11.7 | +4.3 to +8.0 |  |
| SILK 16k c1 DTX | 6.37 | 2.26x | 2.13x | 2.34x | 1.31x | 1.53x | 22028 | 3.18 | 2.68 | 0.891 | 2.7/3.1/13.9/11.7 | +5.0 to +9.1 |  |
| SILK 16k c3 | 6.89 | 2.09x | 1.99x | 2.17x | 1.29x | 2.24x | 22028 | 3.61 | 3.24 | 0.921 | 2.7/2.6/11.6/11.0 | +3.0 to +6.5 |  |
| SILK 16k c3 DTX | 6.34 | 2.27x | 2.14x | 2.35x | 1.31x | 2.24x | 22028 | 3.46 | 2.98 | 0.909 | 2.9/2.9/12.2/11.0 | +3.5 to +7.2 |  |
| SILK 16k c5 | 7.01 | 2.05x | 1.95x | 2.13x | 1.28x | 3.56x | 22028 | 3.84 | 3.57 | 0.937 | 2.6/2.8/9.4/10.3 | +1.0 to +4.3 |  |
| SILK 16k c5 DTX | 6.43 | 2.24x | 2.11x | 2.32x | 1.31x | 3.56x | 22028 | 3.66 | 3.22 | 0.923 | 2.8/2.8/9.7/10.3 | +1.6 to +4.3 | yes |
| SILK 20k c0 | 8.87 | 1.62x | 1.58x | 1.67x | 1.20x | 1.41x | 20748 | 3.69 | 3.37 | 0.933 | 2.6/2.7/9.2/10.7 | +0.9 to +3.9 |  |
| SILK 20k c0 DTX | 8.09 | 1.78x | 1.72x | 1.83x | 1.23x | 1.41x | 20748 | 3.53 | 3.06 | 0.919 | 2.7/2.7/9.9/10.7 | +1.6 to +4.8 |  |
| SILK 20k c1 | 8.64 | 1.67x | 1.61x | 1.72x | 1.21x | 1.53x | 22028 | 3.67 | 3.30 | 0.931 | 2.7/2.5/10.7/10.6 | +2.2 to +5.8 |  |
| SILK 20k c1 DTX | 7.92 | 1.82x | 1.75x | 1.87x | 1.24x | 1.53x | 22028 | 3.52 | 3.01 | 0.917 | 2.7/2.5/10.9/10.6 | +2.2 to +6.1 |  |
| SILK 20k c3 | 8.59 | 1.68x | 1.62x | 1.73x | 1.21x | 2.26x | 22028 | 3.91 | 3.58 | 0.944 | 2.6/2.4/9.3/10.2 | +1.2 to +3.8 |  |
| SILK 20k c3 DTX | 7.89 | 1.82x | 1.75x | 1.88x | 1.24x | 2.26x | 22028 | 3.73 | 3.23 | 0.929 | 2.8/2.8/9.9/10.2 | +1.6 to +4.5 |  |
| SILK 20k c5 | 8.70 | 1.65x | 1.60x | 1.71x | 1.20x | 3.57x | 22028 | 4.09 | 3.85 | 0.956 | 2.5/2.5/8.0/10.2 | +0.1 to +2.3 |  |
| SILK 20k c5 DTX | 7.97 | 1.80x | 1.74x | 1.86x | 1.24x | 3.57x | 22028 | 3.87 | 3.43 | 0.940 | 2.8/2.6/8.2/10.2 | +0.1 to +2.7 | yes |
| SILK 24k c0 | 10.70 | 1.35x | 1.32x | 1.37x | 1.12x | 1.41x | 20748 | 3.94 | 3.68 | 0.951 | 2.8/2.3/8.6/9.9 | +0.4 to +3.2 |  |
| SILK 24k c0 DTX | 9.75 | 1.48x | 1.44x | 1.51x | 1.16x | 1.41x | 20748 | 3.75 | 3.31 | 0.936 | 2.7/2.3/8.9/9.9 | +0.6 to +3.4 |  |
| SILK 24k c1 | 10.51 | 1.37x | 1.35x | 1.40x | 1.13x | 1.54x | 22028 | 3.94 | 3.65 | 0.951 | 2.6/2.2/8.2/9.9 | +0.1 to +2.5 |  |
| SILK 24k c1 DTX | 9.61 | 1.50x | 1.46x | 1.53x | 1.17x | 1.54x | 22028 | 3.75 | 3.28 | 0.935 | 2.8/2.3/8.5/9.9 | +0.5 to +2.7 |  |
| SILK 24k c3 | 10.49 | 1.37x | 1.35x | 1.40x | 1.13x | 2.27x | 22028 | 4.10 | 3.85 | 0.959 | 2.8/2.4/8.0/9.8 | -0.1 to +2.4 |  |
| SILK 24k c3 DTX | 9.59 | 1.50x | 1.47x | 1.53x | 1.17x | 2.27x | 22028 | 3.88 | 3.44 | 0.943 | 2.7/2.6/8.0/9.8 | +0.1 to +2.2 |  |
| SILK 24k c5 | 10.54 | 1.37x | 1.34x | 1.40x | 1.13x | 3.59x | 22028 | 4.22 | 4.03 | 0.969 | 2.6/2.5/7.8/9.9 | +0.1 to +1.8 |  |
| SILK 24k c5 DTX | 9.64 | 1.49x | 1.46x | 1.52x | 1.16x | 3.59x | 22028 | 3.98 | 3.56 | 0.951 | 2.6/2.6/8.1/9.9 | +0.3 to +2.2 |  |
| SILK 32k c0 | 14.26 | 1.01x | 1.01x | 1.01x | 1.00x | 1.42x | 20748 | 4.20 | 4.00 | 0.971 | 2.7/2.3/7.5/8.9 | -0.5 to +1.8 |  |
| SILK 32k c0 DTX | 13.00 | 1.11x | 1.10x | 1.11x | 1.04x | 1.42x | 20748 | 3.97 | 3.55 | 0.954 | 2.7/2.5/7.6/8.9 | -0.4 to +2.0 |  |
| SILK 32k c1 | 13.97 | 1.03x | 1.03x | 1.03x | 1.01x | 1.55x | 22028 | 4.19 | 3.96 | 0.970 | 2.7/2.3/7.1/9.7 | -0.9 to +1.4 |  |
| SILK 32k c1 DTX | 12.79 | 1.13x | 1.12x | 1.13x | 1.05x | 1.55x | 22028 | 3.96 | 3.52 | 0.953 | 2.7/2.6/7.0/9.7 | -1.0 to +1.2 |  |
| SILK 32k c3 | 13.97 | 1.03x | 1.03x | 1.03x | 1.01x | 2.28x | 22028 | 4.26 | 4.08 | 0.975 | 2.8/2.4/6.8/9.5 | -1.1 to +0.9 |  |
| SILK 32k c3 DTX | 12.78 | 1.13x | 1.12x | 1.13x | 1.05x | 2.28x | 22028 | 4.02 | 3.61 | 0.957 | 2.8/2.6/7.1/9.5 | -0.8 to +1.2 |  |
| SILK 32k c5 | 13.98 | 1.03x | 1.03x | 1.03x | 1.01x | 3.61x | 22028 | 4.32 | 4.16 | 0.981 | 2.7/2.4/6.9/9.6 | -1.0 to +1.1 |  |
| SILK 32k c5 DTX | 12.79 | 1.12x | 1.12x | 1.12x | 1.05x | 3.61x | 22028 | 4.06 | 3.66 | 0.963 | 2.7/2.5/7.0/9.6 | -0.9 to +1.3 |  |
