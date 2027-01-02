# Live transcript and translation writes

The [listen supervisor](../live-listen.md#8-websocket-task-supervision) polls every 0.6 seconds after
silence so the first transcript can reach the client before the first Pusher frame. During capture,
speech, speaker updates and queued translations share a 1.1-second interval per conversation.
Speech gets the first turn. A deferred translation batch gets the next turn, even during continuous
speech. Other conversations can still drain in the same tick.

With the translation demand gate enabled, the provider holds its reservation until the transaction
confirms each result. A failed batch gets one retry. A second failure releases the reservation without
marking the text translated. Shutdown bypasses the interval and drains pending results before waiting
for providers. Translations produced during the final flush still write immediately. The gate-off path
and audio timeline selection are unchanged.

See `tests/unit/test_live_commit_interval.py` for timing, batching, stale sources and reservation release,
and `testing/e2e/test_desktop_batch_only.py` for the desktop capture and rollback paths.
