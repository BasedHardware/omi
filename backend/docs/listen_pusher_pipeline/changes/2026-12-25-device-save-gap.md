# Save audio just outside its recording (SCA-9435)

[The save](2026-12-23-changed-device-save.md) kept an upload from a later recording of a session only if its audio lay
inside that recording's own times. It now also keeps audio up to 30 minutes outside them, the limit already used when
the session began in the recording itself. The phone still gets its 409.

**How it could be the wrong recording:** the time may belong to the earlier recording, to one in between, or to one the
person deleted. All three are refused:

- the audio must start more than 60 seconds after the earlier recording ended;
- no other recording of the same session may touch that time, including one merged elsewhere;
- no deletion record may fit it. A record without a usable start, one of a merged recording, or more than 64 records
  since then count as a possible match.

Every write checks this again, so a recording deleted during a save leaves no copy. The copy is stored under the
recording the phone named, and is erased with it.

Tests: `tests/unit/test_record_wal_device_save_gap.py`, and the real queries in `test_record_wal_handoff_emulator.py`.
