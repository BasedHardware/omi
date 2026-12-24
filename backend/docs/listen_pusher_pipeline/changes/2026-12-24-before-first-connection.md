# Sound from before an Omi's first connection

An Omi on firmware 3.0.23 or newer records before it has met a phone. The app uploads that sound with an estimated
start (`_clke<run>_` in the file name).

`sync_local_files_v2` now stops an upload when every file is an Omi recording with an estimated start more than 60
seconds before the account's first Omi use. The originals go to `raw-sync/{uid}/` with
`reason=before_first_connection`, and the phone gets the existing empty 200. Nothing is transcribed, charged or shown.
A storage or read failure answers the retryable 503. Everything else is unchanged, including mixed uploads.

`first_omi_use_at` on `users/{uid}` is written once, when the app first asks about an Omi for an account that already
has dated conversations (`POST /v1/users/devices/pairing-state`, `mark_paired=false`). Accounts without any keep using
`first_pairing_seen_at`. No answer to the app changes.

No flag: reverting the change turns it off. Stored originals stay and do not come back by themselves.

Code: `utils/sync/pre_connection_gate.py`, `database/device_pairing_state.py`.
Tests: `tests/unit/test_sync_pre_connection_gate.py`.
