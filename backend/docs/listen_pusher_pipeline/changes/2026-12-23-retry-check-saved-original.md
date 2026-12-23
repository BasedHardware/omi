# A saved original no longer blocks the retry check for its siblings (SCA-9435)

`POST /v2/sync-local-files/privacy-check` tells the app whether a file it parked may try again. It refused any
conversation with a separately saved phone original (`record_wal_original_v1`), so saving one file kept every
other parked file of that recording parked. A saved original changes nothing else in the recording, so it no
longer refuses. Settled, merged and retained-donor custody still do.

The answer is only advice. It grants no custody, and an upload still runs every check.

`omi_record_wal_handoff_resume_check_total{result}` counts `allowed`, `refused` and `unset`. `unset` means the
account never chose a cloud sync setting. It stays refused, and the reply adds `"unset": true` so the app does not
record it as that recording's final answer. Released apps accept only the exact `{"allowed": true}`, so they still
read it as a refusal. On 2026-12-23, 3,110 of 179,333 accounts had the setting on, 3,548 had it off, and the rest
had not chosen (one aggregate count of `users`).

Tests: `tests/unit/test_sync_disabled_resume.py`.
