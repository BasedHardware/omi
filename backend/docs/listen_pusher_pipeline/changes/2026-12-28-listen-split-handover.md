# Listen splits and reconnects

A producer holding a recording now runs the calendar and speaker reads alongside binding.
The five-second poll, three-second admission budget and one-second cleanup wait leave a second
inside the [ordinary reconnect wait](../record-seal-and-scheduling.md#mobile-server-batch-reconnect-grace).
Claims and pointer transactions still run outside the admission deadline.

When another socket owns the continuation, the lifecycle split leaves its pointer and Redis entry
alone, keeps the current recording and tries again a minute later. It doesn't close: a phone that
reconnects with the same client ID attaches to the original row, not to the winner. Only a confirmed,
unused create can be retired. A changed creator or received sound prevents cleanup. Full-row
rollover can still resume the winning continuation.

`outcome=create_failed` names the first real error and the seconds each step took.

No new flag or wire field. The change ships with the Python listener.
See [synthetic split and cancellation tests](../../../tests/unit/test_listen_generation_cleanup.py).
