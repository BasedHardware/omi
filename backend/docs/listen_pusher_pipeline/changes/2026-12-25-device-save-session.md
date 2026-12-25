# Save audio sent with another session id of the same recording (SCA-9435)

A recording keeps the session id it was started with. A phone can send its audio with a second id, which
[the save](2026-12-23-changed-device-save.md) refused. It now accepts that id if the server's own session record binds
it to this recording and this account. The phone still gets its 409.

**How it could be the wrong recording:** a second phone's id, or audio from after the id moved on to a later recording.

- An id bound to any other recording, or to none, is refused. A second phone's id is bound to its own recording.
- The audio must be within 30 minutes of the recording, and no other recording of that id, kept or deleted, may hold
  its time. Unclear deletion records count as a match.

Every write checks this again. The copy is stored under the recording, is erased with it, and records the id that sent
it. The count of audio already on the server does not change: it still skips these uploads.

Tests: `tests/unit/test_record_wal_device_save_session.py`.
