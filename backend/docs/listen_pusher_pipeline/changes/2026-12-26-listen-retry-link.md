# Retry playback metadata for stored Listen audio

If a second refusal is in the playback marker or recording metadata, the
existing Python Listen settler gets one more chance before intake moves to
another pod. It gets up to five seconds while connected. A third failure or
timeout restores the existing close path on the next intake check. Shutdown,
memory limits and the disconnected hold deadline still take precedence.
The final attempt uses the settler's backoff. Reaching the intake timeout
leaves the existing close and finish waits intact. Only a failed attempt
can end those waits early. An account-wide deletion gate pauses the timer
for every waiting channel. In-flight calls keep their deadlines. Resumed
attempts get a new timer while connected and retain the same retry limit.

For a stored pack the retry verifies both object generations and their
digests by reading metadata. It checks the regional receipt when applicable.
It writes neither object. It checks the source, consent and any registered
writer before retrying and again before issuing a receipt. A confirmed
playback marker leaves only the recording update to retry. Writer settlement
can still repair an unconfirmed marker. Storage alone cannot prove playback.

An existing account with no cloud sync setting uses the account default.
The recording still needs explicit consent. A custom transcription source
can retry outside batch mode. Deleted and blocked intervals must be known
and disjoint from the entire pack, including fractions of a second. The
checks run again before acknowledgement. Settlement at writer close keeps
its separate whole-recording policy.

An expired stored pack logs a correlation value. With an already authorized
object reference, compare the first 32 hex digits of SHA-256 over the UTF-8
string `listen-pack-v1/{session}/{channel}/{first}`. The server generates a
random UUID per session. Keep object names, session material and source
identifiers out of logs and metric labels.

Reverting this change restores the earlier reconnect policy. No consumer,
historical scan, wire change or new deployment setting is required.
