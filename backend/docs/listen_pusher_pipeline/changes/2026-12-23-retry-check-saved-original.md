# Retry check: files parked without a reason, and siblings of a saved original (SCA-9435)

`POST /v2/sync-local-files/privacy-check` tells the app whether a file it parked may try again. The answer is only
advice. It grants no custody, and an upload still runs every check.

**Privacy rule.** The check requires an explicit cloud sync choice, even though the setting defaults to on, because
it was built for files refused for a privacy reason. Older app builds also parked files without keeping a reason.
The app now sends `"no_stored_reason": true` for those only. For them, an account that never chose counts as on, as
it already does for ordinary uploads. Without the field nothing changes. An explicit false, a null, own-key
transcription, or cloud sync off on either recording still refuses.

An account that turned sync off cannot look like one that never chose. `set_user_private_cloud_sync_enabled` is the
only writer, it stores an explicit boolean, and every other write to the user document is a merge or a field update.
Only account erasure removes the field, and it removes the recordings and their session bindings with it.

On 2026-12-23, 3,110 of 179,333 accounts had the setting on, 3,548 had it off, and the rest had not chosen (one
aggregate count of `users`).

**Saved originals.** The check refused any conversation with a separately saved phone original
(`record_wal_original_v1`), so saving one file kept every other parked file of that recording parked. A saved
original changes nothing else in the recording, so it no longer refuses. Settled, merged and retained-donor custody
still do.

`omi_record_wal_handoff_resume_check_total{result}` counts recordings, not files: `allowed`, `allowed_unset` (only
the new rule let it through), `unset` (refused for the missing choice) and `refused`.

A server without this change answers 422 to the new field. The app treats that as no answer and asks again later.

Tests: `tests/unit/test_sync_disabled_resume.py`.
