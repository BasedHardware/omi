# Retry playback metadata for stored Listen audio

If a second refusal is in the playback marker or recording metadata, the
existing Python Listen settler gets one more chance before intake moves to
another pod. It gets up to five seconds while connected. A third failure or
timeout restores the existing close path on the next intake check. Shutdown,
memory limits and the disconnected hold deadline still take precedence.
Account-wide deletion gates keep their existing wait policy.

For a stored pack the retry verifies both object generations and their
digests by reading metadata. It checks the regional receipt when applicable.
It writes neither object. It checks the source, consent and any registered
writer before retrying and again before issuing a receipt. A confirmed
playback marker leaves only the recording update to retry. Writer settlement
can still repair an unconfirmed marker. Storage alone cannot prove playback.

An expired stored pack logs a correlation value. With an already authorized
object reference, compare the first 32 hex digits of SHA-256 over the UTF-8
string `listen-pack-v1/{session}/{channel}/{first}`. The server generates a
random UUID per session. Keep object names, session material and source
identifiers out of logs and metric labels.

Reverting this change restores the earlier reconnect policy. No consumer,
historical scan, wire change or new deployment setting is required.
