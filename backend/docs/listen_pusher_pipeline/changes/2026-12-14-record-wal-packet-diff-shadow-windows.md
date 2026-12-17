# 2026-12-14: shadow `chunks/` capture windows, unframed zero-sample manifests, and zero-latency detached execution (SCA-5807)

## What changed

- **Shadow-only `chunks/` capture-window slices (`chunk_window`).** `ArtifactStore.load_record_source_table` reads the
  AAD-authenticated `(capture_at, references)` from `OMIRECORD1` without extra GCS reads. In `shadow` mode only
  (`enforce=False`), `_derive_slices` accepts `chunks/{uid}/{cid}/...` references in
  `{private_archive_bucket(), derived_audio_bucket()}` (excluding empty string) with valid `start_frame >= 0`,
  `frames > 0`, `sample_rate == 16000`, and no traversal, deriving 48 kHz `CLOCK_RATE` capture windows
  `[tick(capture_at) + start_frame * 3, tick(capture_at) + (start_frame + frames) * 3]` (merged across overlapping or
  adjacent slices) with zero `chunks/` GCS downloads. `admitted_positions` matches `chunk_window` slices with a 1-tick
  float-rounding tolerance and strictly rejects them when `allow_chunk_windows=False` (`enforce=True` and
  `record_wal_duplicate`).
- **Unframed zero-sample diagnostic rows + bounded static `check_failed` reason.** In `record_wal_sample._manifest()`,
  `validate_frames(frames, rate, allow_empty=not framed)` (`framed = live.get('frame_schema') == FRAME_SCHEMA`) admits
  zero-sample diagnostic rows on unframed Opus packs while still checking byte offsets, packet digests, and total
  `media.size`, skipping zero-sample `Packet` entries and empty runs in `read_opus_manifest_inventory()`. `check_failed`
  logs a static allowlisted `reason=...` without raw exception strings.
- **Zero HTTP latency in `shadow` mode & thread-safe bounded parallel GCS reads.** Added `threading.Lock` to
  `ArtifactReadBudget`, parallelized `read_opus_manifest_inventory()` (`raw-live/` + `audio-outbox/` listings and
  manifest downloads) and `_load_job_source_tables()` via a shared lazily-initialized process-wide 4-worker pool
  (`parallel_io_executor()` / `run_parallel_io()` with per-call `abort` + cancellation so in-flight reads hold pool
  capacity until finished), and split shadow execution in `live_upload.py` / `record_wal_packet_diff.py` into local-only
  `prepare_shadow` before `_covered()` and detached `launch_shadow` on `storage_executor` after `_covered()` (always
  releasing `_slot` in `finally`).

## Why

Live `backend-sync` shadow telemetry showed 91.8% `not_attested` (from `chunks/`-referenced `OMIRECORD1` intakes),
2.7% `check_failed` (from unframed Opus packs with `samples == 0`), and 5.2% `timed_out` (from serial GCS reads on
congested `sync_executor`). This follow-up keeps `enforce` unchanged and strictly counting-only while eliminating
`backend-sync` HTTP latency impact in `shadow` mode.

Contract: [native record WAL packet-hash diff](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff).
