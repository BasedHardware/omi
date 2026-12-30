# Offline recording export

`AudioPlayerUtils` selects local WALs in timestamp order, resolves platform directories and
playback-cache paths, then sends a data-only job through `compute`. It opens the platform share
sheet on the UI isolate only after the worker returns a complete file. Single-file playback and
sharing use the same decoder as whole-recording export.

`wal_wav_worker.dart` owns byte traversal, length-prefixed disk framing, memory-frame conversion,
native Opus initialization/decoder disposal and PCM WAV writing. Disk input is streamed and PCM
output is buffered to 256 KiB, so decoded memory does not grow with recording duration. A frame
may cross read chunks; complete frames before a truncated tail retain the existing behavior.
Missing local files, corrupt Opus packets and unreadable WAV artifacts retain the established
skip behavior for best-effort recovery. Classic Sync's Share Recording requires every selected
file to contribute audio. It decodes the selected sources directly so a cached WAV cannot mask
a missing original. The sheet and the export check the account session and each source's
row key. If either changes during export the temporary file is discarded before sharing.
Each share keeps its own copy until the platform returns, then removes it even on error.
The file sheet owns the Share Recording action, so moving a recording to Synced can remove the
original row without interrupting the action. A failed attempt shows a message below the action.
Retry clears the message and rechecks the selection. The row shows a spinner and ignores
repeat taps until the handoff finishes. A late result cannot update a dismissed sheet.
Missing, empty or unreadable parts cancel that share and leave the individual files available. Native-library, file-read/write and incompatible-format failures propagate.
Zero-byte payloads contain no audio and are skipped before native Opus can synthesize concealment
samples; decoder typed-list views retain only their selected sample range.

Each job owns a unique scratch directory. Whole-recording jobs delete decoded scratch parts on
success and failure, without deleting input WALs or reused playback caches. `WavCombiner` reads
only the fixed 44-byte PCM header, validates available payload length, streams compatible parts
and publishes by renaming a completed staging file beside the destination. Failure removes
staging and preserves a previous complete destination. The shared header rejects RIFF overflow.

Playback and best-effort sharing can reuse decoded audio keyed by the recording row.
Concurrent recording shares have different output directories.

Save (`shareWalsAsAudio`) and Download all (`shareLocalAudio`) write each WAV, named for when its
recording started (`omi-2026-12-13_14-05-32.wav`, `-2` on a same-second clash), into a folder of
their own under `omi-shared-audio/` and delete that folder once the share call returns. That is
safe for these two: share_plus resolves on iOS only when the activity view controller is gone (its
completion companion's dealloc), and on Android it copies every file into its own `share_plus`
cache folder before the chooser opens. Each save first removes anything else under
`omi-shared-audio/` that no save in progress owns, which clears copies an older version kept until
the next save. Download all estimates the WAV size first and stops with `AudioExportNoSpace` when
free space would fall below `LocalAudioRetention.lowDiskFloorBytes`, where low-storage cleanup of
kept audio starts (Android needs room for share_plus's second copy too).
This export pipeline does not change upload status, capture buffers, recording timestamps,
account ownership or automatic transcription.

## Implementation and verification checklist

- [x] Disk and memory-backed decode plus combination run in the worker.
- [x] Main-isolate platform selection/share calls are covered through the real channel adapter.
- [x] Ordering, corrupt/missing parts, chunk boundaries and empty input have behavioral coverage.
- [x] Scratch cleanup, failed streams, prior-output preservation, retry and concurrent shares have
  behavioral regressions; a failed export never invokes the share channel.
- [x] A CPU-bound decoder fixture demonstrates that UI timer events run during worker execution.
- [x] The native integration uses the real plugin loader/Opus decoder, a 3,601-second synthetic
  Opus/PCM recording and UI pumping; it also exercises fresh-isolate single-file native decode.

Hermetic coverage (including protected spine contracts):

```sh
bash app/test.sh test/unit/audio_player_utils_test.dart test/utils/wav_combiner_test.dart
```

Native simulator/emulator coverage (from `app/`, using the documented dev/local_dev setup):

```sh
bash scripts/validate_mobile_build_config.sh --flavor dev --profile local_dev
OMI_APP_PROFILE=local_dev flutter test integration_test/offline_recording_export_native_test.dart \
  -d <simulator-or-emulator-id> --flavor dev --dart-define=OMI_APP_PROFILE=local_dev
```

This uses synthetic files in the isolated development app, no backend or customer audio. A
simulator run is native codec/export evidence, not a physical-device or receiving-app benchmark.
Current-commit CI and release state belong in the PR; mobile distribution follows merge.
