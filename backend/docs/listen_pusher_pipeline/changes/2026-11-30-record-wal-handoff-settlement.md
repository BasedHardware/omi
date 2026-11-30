# 2026-11-30: native record WAL handoff phase 2, settlement (SCA-5807)

## What changed

- `RECORD_WAL_HANDOFF_ENABLED` moves from a default-off `config_switch` to a default-on `ops_kill`, pinned `true` on
  the two backend services that carried it as `false`. Phase 1 has been receipt-capable on every serving revision
  since 2026-11-15 but was never activated.
- New `RECORD_WAL_HANDOFF_SETTLE_ENABLED` (default on, `ops_kill`). Before handoff on a closed record, the sync
  route compares the upload's 10 ms RMS envelope with the record's committed units at one clock offset per unit,
  using the record's median level per 100 ms window (a click cannot cover speech). When every speech window of the
  phone copy was heard by the record, phase 1 commits the exact originals and one transaction settles them: obligations become
  `settled`, capacity is released, the route answers the covered 200, and the `bp_wh_` status answers `completed`
  (`source_alignment_settled`).
- Uncovered uploads for a closed record are held as in phase 1. Uploads for an open record are never settled:
  they keep today's strict 503 until the record closes.

Contract: [Native record WAL custody handoff (phase 2: settlement)](../../listen_pusher_pipeline.mdx#native-record-wal-custody-handoff-phase-2-settlement).

## Why

On the owner iPhone (2026-11-25 to 11-29), 65 of 161 late phone-sync recordings were copies of audio the record
lane had already delivered. The phone log showed a standing backlog of about 5,700-5,900 WALs (20-22 h of audio)
that new audio waited behind. Fleet backend-sync at the same hours: 47.5k of 52.3k 5xx (17:30Z) and 83.1k of 84.6k
(23:15Z) were `audio_coverage_unproven` custody waits. The strict check compares PCM bytes, and an independently
decoded Opus copy is rarely byte-identical to the record (`audio_bytes_differ` is about two thirds of refusals), so
these copies are refused on every retry. The phone keeps them and retries them indefinitely.

The envelope check asks whether the record heard sound wherever the copy has sound, which does not depend on the
decoder. Custody does not depend on it either: settlement runs only after phase 1 has stored every exact original,
and the originals stay retained. A wrong covered answer can cost transcript (quiet speech the record missed), never
audio.

## Cost

Per settled upload: one decode of the upload (already done by the strict path), one fetch of each overlapping
record unit, the phase 1 writes, and one settlement transaction (bundle and file rows, two capacity ledgers).
Uncovered outcomes are memoized under the existing coverage-wait key, so a retry does not decode again.

## Known limits

- Held originals that are not covered (record gaps) still wait for transcription, which is not built yet
  (phase 2b). They hold capacity (256 MiB / 200 files per owner, 4 GiB / 10,000 files global). When a cap is
  reached, new uploads get the original strict 503: the same behaviour as today, not a loss.
- Records closed before this change are only reached when the phone retries, which it does today on every pass.

## Rollout, metrics, rollback

On by default. Release watches:
- `omi_record_wal_handoff_settlements_total{outcome}`
- `omi_record_wal_handoff_pending_files` and `omi_record_wal_handoff_pending_bytes`
- `omi_record_wal_handoff_capacity_refusals_total`
- sync 5xx by reason

Done check: the owner phone-sync lag p50/p90 on a fresh snapshot, and backend-sync `audio_coverage_unproven` 503s
per hour.

Rollback:
- `RECORD_WAL_HANDOFF_SETTLE_ENABLED=false` stops new settlements; settled receipts keep answering `completed`.
- `RECORD_WAL_HANDOFF_ENABLED=false` returns new uploads to phone custody; accepted receipts, status readers and
  erasure stay live.
