# Desktop storage refusal and local replay

An exhausted held-audio reservation used to look like a transport failure.
A reconnect could repeat it indefinitely, and a successful send could
precede refusal. The [opt-in protocol](../live-listen.md#desktop-storage-pause)
preserves final flush, archive shutdown and loss accounting. No change to
allowance, provider routing, mobile WAL, shared receipts or server retention.

## Before any rollout

Use synthetic fixtures only. Pipeline owns the pre-live gate. Leave
`OMI_LISTEN_RECOVERY_DIR` unset by default. Setting it to a private directory
exposes **Settings → Transcription → Local audio recovery**. Each account
must turn the switch on before a new conversation can create local copies.
Stop capture before changing that preference. Refresh to list finished parts,
play or stop in memory, and confirm permanent deletion. Deleting audio or
disabling recording leaves a recognized pause intact. With consent withdrawn,
a subsequent start must still confirm cloud capacity before connecting.

An account key in macOS Keychain or wrapped with Electron safeStorage
protects each AES-GCM frame, bound to the clip and offset. Audio is synced
before dispatch. The app retains complete frames after an interrupted write.
A failed local write stops capture. Each part holds up to five minutes.
The per-account limit is 1 GiB, including encrypted frame overhead. No
eviction to make room. Expiry runs at launch, every minute while running
and when accessing storage. It removes completed parts aged 24 hours across
accounts, including signed-out accounts. An earlier draft WAV is migrated
without enabling future recording. Migration needs working secure storage
and space for the encrypted copy. On failure the original remains until
migration can finish or the file expires. Never put real audio in test roots.

Playback requires the authenticated account. On Windows main verifies the
relayed Firebase token and refuses access when verification is unavailable.
The app drops playback on sign-out. Key loss makes retained audio unreadable.
The protection boundary is the app account and the current OS user profile.

Within one recording, the ordinary reconnect queue replays unsent audio up
to its memory bound. Earlier overflow is recoverable locally. Never inject
a prior recording into a new conversation. The raw desktop protocol has no
durable per-frame deduplication key. Automatic replay of uncertain sends
could create duplicate audio, billable time or segments.

## Verification and rollback

Use numbered synthetic mono frames. Refuse a reservation after successful
writes, let watchdogs expire, stop and reopen the recorder, return unavailable
then available, and compare the ordered PCM with the original. Exercise
generic 1011, old clients, notice failure, stale callbacks and disk exhaustion.
See test_live_cap_hold.py, test_listen_storage_capacity.py,
TranscriptionServiceReconnectReplayTests.swift and omiListen.reconnect.test.ts.

After approval, compare matching 24-hour windows before and after canary.
Use sum of increase over 24h for each series and normalize by capture hours.
Both omi_held_content_live_storage_quota_refusals_total and
omi_listen_rollout_session_branches_total{dispatch="not_attempted",outcome="no_transcript"}
should fall. Check omi_held_content_capture_total by kind. Stop on higher
lost capture, any new mismatch or unauthorized acknowledgement, or missing
local playback. Verify input duration against files and received samples
independently. Fewer sockets alone cannot establish recovery. Repeat at
seven days. Investigate remaining no-dispatch failures separately.

Disable LISTEN_DESKTOP_STORAGE_PAUSE_ENABLED first. Keep the authenticated read
serving until paused clients drain. Turn off new copies, then allow expiry
or confirmed deletion before removing OMI_LISTEN_RECOVERY_DIR on the next
launch. An unset root disables cleanup and playback too. Revert the server
after drain.
