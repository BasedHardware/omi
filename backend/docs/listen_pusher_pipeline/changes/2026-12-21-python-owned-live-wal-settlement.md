# Python-owned live WAL settlement under a Go pin

A Go-pinned owner's `batch_live_v1` recording that Go never claimed now settles its phone WAL on the
Python path ([handoff phase 1](../record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-1),
[phase 2](../record-seal-and-scheduling.md#native-record-wal-custody-handoff-phase-2-settlement)) instead of
waiting in the read-only Go replay (SCA-9435, #29267, #29425, #29433).

- **Per-recording fence.** `python_owns_recording` replaces the owner-level `python_owns_wal` in the handoff
  commit, the duplicate settlement and the live alias. Inside each transaction it passes when the owner pin is
  Python or neither `{uid}/{record content}` nor `{uid}/{WAL content id}` holds `engine == 'go'`.
- **Reciprocal Go fence.** Go's native_record claim writes `engine: 'go'` on `{uid}/{record content}` in a
  transaction that refuses a row with `record_wal_handoff_present` (written by the handoff commit), so the two
  lanes never both hold one recording.
- **Routing.** `registered_record_response(replay_pin=...)` sends only Go-fenced recordings to
  `_external_replay`; the rest run duplicate, handoff and `record_envelope_v2` settlement. Record gap fill stays
  off whenever a replay pin is present.

No new flag. Emulator proof: `tests/unit/test_record_wal_handoff_emulator.py`.
