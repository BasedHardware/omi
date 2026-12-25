# Sound from before the account existed

An Omi on firmware 3.0.23 or newer records before it has met a phone. The app uploads that sound with an estimated
start (`_clke<run>_` in the file name).

`sync_local_files_v2` now stops an upload when every file is an Omi recording with an estimated start more than
`CLOCK_SKEW_SECONDS` before the account was created. The originals go to `raw-sync/{uid}/` with
`reason=before_account_created`, and the phone gets the existing empty 200. Nothing is transcribed, charged or shown.
The check runs before the lane, minutes and day limits, so the upload never waits for them. The original carries the
conversation id the phone named, so deleting that conversation deletes it.
A storage failure answers the retryable 503. An unknown account age, a mixed upload and everything else go on as before.

The first connection is not the limit. The server can hear of it late (offline, a failed request), and the owner's
first recordings would then be stopped. Sound from between the account and the first connection still gets through.

No flag: reverting the change turns it off. Stored originals stay and do not come back by themselves.

Code: `utils/sync/pre_connection_gate.py`. Tests: `tests/unit/test_sync_pre_connection_gate.py`.
