# Live transcript and translation writes

The [listen supervisor](../live-listen.md#8-websocket-task-supervision) waits 1.1 seconds between normal
transcript drains. The same interval starts speaker flush retries. Disconnect still interrupts the wait.

While the translation demand gate is on, each tick merges ready translations in one transaction per
conversation. The provider keeps its reservation until the transaction confirms each result. Shutdown
drains pending results before waiting for providers, and translations produced during the final flush
still write immediately. The gate-off path and audio timeline selection are unchanged.

The fake-clock and transaction tests in `tests/unit/test_live_commit_interval.py` cover batching,
stale source rejection and shutdown with a live reservation.
