# Storage no longer holds a live session, or late audio, past its limit

With `google-api-core` 2.19.1, a Firestore read given `timeout=10` kept retrying for 300 seconds with a timeout of 0.
`database/firestore_retry.within(seconds)` limits a call and its retries together. A brief failure still recovers.
The reads that hold a late piece of audio use it: the merged-source check, the held-fragment cleanup and the flag
store. Each keeps the number it already had.

All storage steps that end a [live session](../live-listen.md) share 60 seconds, the SDK's own limit for one write.
The clock starts before a step is submitted, so busy workers count too. A step whose time passed before a worker
took it never runs. A write that already runs is not cancelled: its Firestore calls stop at the limit and the session
waits for it. If the deletion check gets no answer, nothing is written for the owner.

The limit covers only the task that ends the session. The transcript loop keeps its own longer limits. If a closing
step fails, the conversation stays open for stale recovery and its summary comes later. A failed usage write no longer
skips finishing the conversation or closing the pusher.

A slow but healthy Firestore sees no difference below 60 seconds in total. The late-audio reads give up after 10
seconds (3 for flags) and the caller treats that like any other failed read.

No flag or data migration. Go has no change: its Firestore calls end with their context deadline.
Tests: [limits](../../../tests/unit/test_firestore_call_limits.py) and
[all peers together](../../../tests/unit/test_session_end_quiet_peers.py).
