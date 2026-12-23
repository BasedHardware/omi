# A saved original no longer blocks the retry check for its siblings (SCA-9435)

`POST /v2/sync-local-files/privacy-check` tells the app whether a file it parked may try again. It refused any
conversation with a separately saved phone original (`record_wal_original_v1`), so saving one file kept every
other parked file of that recording parked. A saved original changes nothing else in the recording, so it no
longer refuses. Settled, merged and retained-donor custody still do.

The answer is only advice. It grants no custody, and an upload still runs every check.

`omi_record_wal_handoff_resume_check_total{result}` counts `allowed`, `refused` and `unset`. `unset` means the
account never chose a cloud sync setting. It stays refused, whatever else is true of the recording. Accounts and
recordings blocked by deletion or migration are answered before this count.

Tests: `tests/unit/test_sync_disabled_resume.py`.
