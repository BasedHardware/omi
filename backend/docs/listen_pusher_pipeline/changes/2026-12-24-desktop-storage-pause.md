# Desktop storage refusal and local replay

An exhausted held-audio reservation used to look like a transport failure.
A reconnect could repeat it indefinitely, and a successful send could
precede refusal. The [opt-in protocol](../live-listen.md#desktop-storage-pause)
preserves final flush, archive shutdown and loss accounting. No change to
allowance, provider routing, mobile WAL, shared receipts or server retention.

## Before any rollout

Keep the desktop opt-in unset outside synthetic tests. Pipeline owns the pre-live
human gate and the finished desktop experience. Local-copy mode writes the
whole conversation as unencrypted PCM WAV before sending, including audio
whose server status is unknown. Use a private local test directory only.
The desktop retains these files across sessions. No automatic removal.
Resolve consent, retention, account cleanup and disk latency before enabling
on real captures. The per-account 1 GiB budget stops new writes at the limit.
An explicit error stops the cloud stream if the copy fails.

Playback of the local file covers the ambiguous tail and survives restart.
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
serving until paused clients drain, then remove OMI_LISTEN_RECOVERY_DIR
on next launch. Keep existing copies. Revert the server after drain.
