# Sound from before the account existed

An Omi on firmware 3.0.23 or newer records before it has met a phone. The app uploads that sound with an estimated
start (`_clke<run>_` in the file name).

`sync_local_files_v2` now stops an upload when every file is an Omi recording with an estimated start in the last
12 hours before the account was created, more than `CLOCK_SKEW_SECONDS` before it. The originals go to `raw-sync/{uid}/` with
`reason=before_account_created`, and the phone gets the existing empty 200. Nothing is transcribed, charged or shown.
The check runs before the lane, minutes and day limits, so the upload never waits for them. The original carries the
conversation id the phone named when it was first stored, so deleting that conversation deletes it, also when both happen
at once. Deleting the account always does. If the phone later sends the same file in another upload and that one is
transcribed, cancelling it or deleting its conversation leaves the kept original. An original stored without a
conversation id goes only with the account. Turning cloud audio storage off later erases no kept original.
A storage failure answers the retryable 503. An unknown account age, a mixed upload and everything else go on as before.

The first connection is not the limit. The server can hear of it late (offline, a failed request), and the owner's
first recordings would then be stopped. Sound from between the account and the first connection still gets through.

The estimate can be too early. An Omi that still holds dated sound from an earlier use counts on from that old date.
Sound estimated more than 12 hours before the account therefore gets through: 99.8% of the sound this rule is for was
dated later than that (453 new accounts, December 2026).

Three cases remain where the owner's own sound is stored and not shown. An Omi still holds older dated sound, and that date
plus the unread sound after it lands between 12 hours and `CLOCK_SKEW_SECONDS` before the account. Or the phone clock is
slow by more than `CLOCK_SKEW_SECONDS` (one hour slow: the first 50 minutes). Or a person deleted their account, or signed
in another way and got a new one, and the same Omi still held undated sound from the hours before it.

No flag: reverting the change turns it off. Stored originals stay and do not come back by themselves.

Code: `utils/sync/pre_connection_gate.py`. Tests: `tests/unit/test_sync_pre_connection_gate.py`.
