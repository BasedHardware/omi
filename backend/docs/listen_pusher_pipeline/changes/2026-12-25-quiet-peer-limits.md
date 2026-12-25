# A peer that goes quiet no longer holds a session open

Ending a [live session](../live-listen.md) could wait on a speech supplier, the pusher or Firestore for longer
than the limit in the code. With `websockets` 12.0, `close()` swallows cancellation (a 2 second abort took 22) and
a `send` to a peer that stopped reading never returned. With `google-api-core` 2.19.1, a read given `timeout=10`
kept retrying for 300 seconds with a timeout of 0.

`utils/peer_socket.py` now closes and sends within a limit and then drops the connection.
`database/firestore_retry.within(seconds)` limits a call and its retries together. A brief failure still recovers.

| Wait | Limit | Why |
|---|---|---|
| Supplier close | 2 s | Follows the drain, when nothing is owed |
| Supplier takes no queued audio during the drain | 10 s | Restarts whenever audio moves; Modulate's existing value |
| Pusher send | 10 s | The frame stays queued and goes to the replacement connection |
| Pusher close | 10 s | A drop discards unread bytes, so keep about what the library gave |
| Realtime relay send | 20 s | Equals the ping timeout that cannot fire behind it |
| Storage, all closing steps together | 60 s | The SDK's own limit for one write, so a transcript write under way is not cut short |

The storage limit covers only the task that ends the session. The transcript loop keeps its own longer limits. If a
closing step fails, the conversation stays open for stale recovery and its summary comes later. Audio the pusher
never took is logged with its size and is still in the raw archive when the durable outbox is on. Audio a supplier
never took is reported as undelivered: a live session fails over, and a voice message fails instead of returning a
transcript without its end.

No flag or data migration. Go has no change: its Firestore calls end with their context deadline.
Tests: [sockets](../../../tests/unit/test_quiet_peer_limits.py) and
[Firestore and session end](../../../tests/unit/test_firestore_call_limits.py).
