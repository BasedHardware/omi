# Refuse `send_blocked_spans` in live-archive and dead-letter repair scripts

- **Date:** 2026-12-31
- **Area:** Offline repair scripts (`backend/scripts/repair_live_archive.py`, `backend/scripts/repair_go_late_audio_dead_letters.py`)

## Summary

Both `repair_live_archive.py` (`nothing_deleted()`) and `repair_go_late_audio_dead_letters.py` (`deleted_part_inside()`) previously checked only `deleted_spans` before reading, transcribing, or releasing recordings/cards, omitting active `send_blocked_spans` (`database.recording_cuts.SEND_BLOCKED`) holds.

- **`repair_live_archive.py`:** `nothing_deleted()` now delegates to `recording_cuts.shows_deletion(row)` so any recording carrying either `deleted_spans` or `send_blocked_spans` is refused as `deleted_part` before audio is listed, downloaded, or sent for transcription in `find`, `plan`, and `apply`.
- **`repair_go_late_audio_dead_letters.py`:** `deleted_part_inside()` now inspects both `deleted_spans` and `send_blocked_spans` across a card's recordings before releasing the card for quiet note generation.

## Operator impact

- Strictly read/admission-hardening: narrows eligible recordings to exclude active `send_blocked_spans` holds; introduces no new flags, migrations, or background tasks.
- Existing `Purge` semantics in `repair_live_archive.py` are unchanged (ledgers purge on permanent `deleted_spans` or conversation deletion, not transient `send_blocked_spans`).

## Verification

- `pytest -q backend/tests/unit/test_repair_live_archive.py backend/tests/unit/test_repair_live_archive_notes.py backend/tests/unit/test_repair_go_late_audio_dead_letters.py` (parametrized across both `deleted_spans` and `send_blocked_spans`)
- `make preflight`
