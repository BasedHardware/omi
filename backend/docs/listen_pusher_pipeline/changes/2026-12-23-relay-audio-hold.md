# Keep relay audio when storage refuses one write

Pusher's legacy private cloud sync treated any deletion gate as a permanent account
deletion and dropped the rest of the session. The gate also covers deletions of a single
other conversation, so the refusal is usually short. The loop now keeps its batches in
order and retries, and drops them only for the reasons listed in the
[runbook](../../runbooks/audio-durable-outbox.md#relay-audio-that-waits-for-a-deletion-gate).
The rule for a final deletion is Listen's (`utils/other/live_audio_hold.py`).

Partial batch playback stopped at the first chunk whose key already held different bytes.
It now records the conflict, keeps the stored bytes and writes the remaining chunks.

`AUDIO_REFUSAL_KEEP_ENABLED` (default on) controls both. The default durable relay path
does not change. No wire, payload or stored format changes.
