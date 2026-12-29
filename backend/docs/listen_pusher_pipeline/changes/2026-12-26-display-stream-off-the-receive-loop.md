# The receive loop no longer waits for the display-only stream

Follows [the note on closing the display stream](2026-12-26-display-stream-close.md).

**Sending.** `WatchedStream.flush` puts the decoded audio into a buffer of at most 8 s and returns. A task of the stream
(`_pump`) sends it and is the only place that waits for the provider, for at most 10 s per reopen. When the buffer is
full the oldest audio falls out of the display; the archive has all of it, because it is written first. So a slow
provider can no longer keep frames that already arrived out of the archive when the session ends, and cancelling the
receive loop always ends it.

**Faults.** The once-a-second check is a lifetime task, and a session ends when one of those does. A fault inside the
check or while closing a stream is logged and does not end it.

**Closing.** Each provider stream is closed by a background task of its own that the end of the session does not cancel.
A close that raises is tried once more. A stream the session closed on purpose, also during a connect or a reopen, does
not count towards the three failures after which the stream stays off until the page is opened again.

**Blocked accounts.** When `owner_persistence_blocked` is set, the stream closes at once and everything that waits is
cancelled, not only at the next check. The block is also asked for at the write itself: before the connect, before the
settings and before every audio write (`may_send` in `utils/stt/soniox.py`), and for a line once the phone's writer is
free (`send_text_if` in `utils/ws_drain.py`). A write that is already on its way is not taken back. Other callers of
both modules are unchanged.
