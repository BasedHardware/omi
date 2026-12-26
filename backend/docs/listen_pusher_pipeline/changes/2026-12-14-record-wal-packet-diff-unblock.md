# 2026-12-14: unblock `record_wal_packet_diff` shadow readback (counting-only) (SCA-5807)

## What changed

- **Shadow-only check-time slice derivation when `wal_duplicate_source_v1` is absent.** In production, 0 of 1,496 finished
  records carried `wal_duplicate_source_v1`, so 100% of non-busy shadow checks exited `not_attested`. When
  `attestation['slices']` is absent in `shadow` mode on a non-coalesced, closed, non-partial record
  (`record_audio_closed is True`, not `record_audio_partial`, not `record_upload_failed`, not
  `record_wal_handoff_present`), `record_wal_packet_diff` now derives the exact admitted `raw-live/` slices (`path`,
  `generation`, `offset_frame`, `frames`) from every committed record job's AAD-authenticated `OMIRECORD1` manifest
  (`ArtifactStore.load_record_references`, no audio fetch or decode). `enforce` strictly requires explicit intake
  attestation (`wal_duplicate_source_v1`) and returns `not_attested` without reading manifests when it is absent. Any
  uncommitted job (`state != 'committed'`), `artifact_missing`, `live_receipt_overlap_samples`, privacy-generation
  mismatch, missing/non-`OMIRECORD1` manifest, or zero `raw-live/` slices fails closed as `not_attested`. Parity with
  `record_wal_source.attest` and overlap trimming is preserved identically.
- **Opus-only live inventory (`read_opus_manifest_inventory`).** Production `raw-live/{uid}/{cid}/` folders contain
  both Opus packs (`omi-wal-uint32le-opus-v1`) and server-decoded `pcm16le` / `flac` objects (many lacking
  `source_layout='mono'`), which caused `read_manifest_inventory` to raise `ValueError` (`check_failed`) on 399/399
  sampled conversations. `record_wal_packet_diff` now skips derived `pcm16le`/`pcm8-u8`/`flac` objects and ignores
  their manifests in `audio-outbox/{uid}/{cid}/`, while keeping every strict integrity check (`sha256`, `encrypted`,
  `conversation_id`, `clock_source`, `consent_state`, `custody_schema`, `source_layout='mono'`, `generation` /
  `metageneration`, length, `validate_frames`) on every selected Opus pack. Existing `record_wal_sample.py` and
  `record_wal_duplicate.py` behavior is unchanged.
- **Bounded production caps and per-check observability.** Raised packet-diff caps from `MAX_PACKS = 6` / `16 MiB` /
  `20 objects` (exceeded by 366/399 total and 208/399 Opus-only conversations) to `MAX_LISTED_OBJECTS = 512`,
  `MAX_PACKS = 128`, `MAX_DERIVED_JOBS = 128`, `MAX_MANIFEST_TOTAL = 48 MiB`, `MAX_SLICES = 4096`, and
  `MAX_OBJECTS = 600` (multi-page listing via `_list_bounded`, keeping `DEADLINE_SECONDS = 5.0` and single-slot
  `_slot` concurrency). Added unlabelled GMP-scraped histograms
  `omi_record_wal_handoff_packet_diff_duration_seconds` and `omi_record_wal_handoff_packet_diff_manifest_bytes`,
  plus `elapsed_ms`, `fetch_bytes`, and `objects` in the structured log.
- **Counting-only & shadow expiry.** `RECORD_WAL_PACKET_DIFF_MODE` stays `shadow` at `10%`
  (`RECORD_WAL_PACKET_DIFF_PERCENT=10`); nothing new is released or accepted. Moved `shadow.readout_by` from
  `2026-12-23` to `2026-12-30` (max 21 days from `created: 2026-12-09` per `check_feature_flag_registry.py`),
  extending `SHADOW_EXPIRES['RECORD_WAL_PACKET_DIFF_MODE']` in `backend/config/shadow_expiry.py` from `2026-12-30`
  to `2027-01-06`.

Contract: [native record WAL packet-hash diff](../record-seal-and-scheduling.md#native-record-wal-packet-hash-diff).

## Why

The Dec 13–14 production read-only audit across 399 sampled 503 conversations showed `record_wal_packet_diff` could
never reach `matched`/`partial`/`unmatched` because of those three blockers (`not_attested` on 0/1,496 intakes,
`pcm16le` objects missing `source_layout='mono'` in 399/399 folders, and `MAX_PACKS=6` exceeded in 208/399
Opus-only folders). Fixing all three in counting-only shadow produces the empirical match rate (`matched`, `partial`,
`unmatched` counted separately alongside `omi_record_wal_handoff_packet_diff_pcm_total`) needed before any
enforcement decision.

## Paper plan: storing and transcribing only the ~19% unmatched audio (follow-up)

In the Dec 13–14 audit, ~19% of refused 503 uploads (~1,170 h/day across ~31% of sampled accounts) hold >= 10 s of
audio present only on the phone (e.g. BLE disconnects, buffered tails, or audio outside the closed record). Once this
shadow readout establishes clean `matched`/`partial`/`unmatched` rates, a follow-up change will handle `partial` and
`unmatched` uploads without dropping audio or duplicating already-covered speech:

1. **Extract & durably store only `unmatched_runs`.** Use `PacketDiff.unmatched_runs` (`file -> ((first_idx, count), ...)`)
   to slice only the unmatched Opus packet runs (plus 1–2 pre-roll packets for Opus decoder priming, whose decoded
   pre-roll PCM samples are discarded before writing). Persist those unmatched spans as create-only custody objects
   (`if_generation_match=0`) under owner/conversation scope, gated by `record_wal_capacity`, before answering `202`/`200`
   to release the phone copy. Any `matched` prefix/interior/suffix is released only after `recheck_manifest_inventory` and
   authority re-verification.
2. **Transcribe only non-overlapping gaps.** Decode each stored unmatched run to 16 kHz mono PCM, map its timestamps
   onto the conversation clock via the anchored `live.start - wal.start` offset (or WAL `capture_start` when wholly
   `unmatched`), clip strictly against committed `jobs` / `record_ranges` so zero covered samples are re-transcribed,
   and enqueue supplemental batch/provider units projecting chronologically into the target conversation with boundary
   segment deduplication.
3. **Privacy, consent, cap-hold, and idempotency.** Enforce `private_cloud_sync_enabled`, `not deleted`,
   `not uses_custom_stt`, `source`/`device` match, and transactional `check_privacy(..., expected_generation)` at read,
   durable custody commit, and transcript projection. Respect monthly transcription allowance (`allowance_hold`): if
   over allowance and not admitted to `allowance_held` custody, keep answering `503` so the phone retains the audio
   without bypassing caps. Key ledger receipts on `(uid, cid, content_id, record_revision, unmatched_run_digests)` so
   retries replay durably without duplicate jobs or segments, and never memoize misses on `RETRYABLE` exits.
