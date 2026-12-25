# A supplier or pusher that goes quiet no longer holds a session open

Ending a [live session](../live-listen.md) could wait on a speech supplier or the pusher for longer than the limit
in the code. With `websockets` 12.0, `close()` swallows cancellation (a 2 second abort took 22) and a `send` to a
peer that stopped reading never returned. `utils/peer_socket.py` now closes and sends within a limit and then drops
the connection.

| Wait | Limit | Why | A slow but healthy peer |
|---|---|---|---|
| Supplier close | 2 s | Follows the drain, when nothing is owed | Its words are already in; it sees a dropped connection |
| Soniox takes no queued audio during the drain | 10 s | Restarts whenever audio moves | Gets all of it, however long it takes |
| Modulate takes all queued audio during the drain | 10 s in total | Its existing value | A longer backlog counts as undelivered |
| Pusher send | 10 s | The session keeps recording meanwhile | Is dropped and reconnected if no buffer space appears |
| Pusher close | 10 s | About what the library gave | Unread frames are lost, and the end is reported as unconfirmed |
| Realtime relay send | 20 s | Equals the ping timeout that cannot fire behind it | The voice session ends |

A cancelled supplier drain closes the connection within the limit and raises. A cancelled voice message route also
refunds its reservation, even when a supplier client reports the cancelled wait as finished.

A `send` that returned only proves that a frame reached a local buffer. The pusher's answer to our close is the
proof that it read them, so an end without that answer is reported, also with empty queues. The pusher recognises
repeated timeline audio, but not transcript batches, speaker samples or legacy audio. Those are sent again only if
they were certainly not written. Otherwise they are reported. The saved transcript is not affected; the live
integrations miss that batch.

Audio a supplier never took is reported as undelivered: a live session fails over, and a voice message fails instead
of returning a transcript without its end.

No flag or data migration. Go has no change. Tests: [sockets](../../../tests/unit/test_quiet_peer_limits.py) and
[voice refund](../../../tests/unit/test_ptt_shadow_refund.py).
