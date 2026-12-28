# Phone upload and close retries

A repeated prepare after commit returns the saved watermark without reopening the producer.
Receipt lookup uses the staged filename for collision suffixes. Held speech joins the recording
on its original clock, keeping stored speakers and the latest end. Legacy `held-live-` offsets
already include the silent lead-in. Usage delivery finishes an outstanding meter step before
starting another one. No switch or wire field changes.

See [sync and recovery](../sync-and-recovery.md), [close replay](../../../tests/unit/test_record_close_v3_contract.py),
[held replay](../../../tests/unit/test_held_replay_clock.py), [receipts](../../../tests/unit/test_sync_collision_receipt.py)
and [usage delivery](../../../tests/unit/test_go_usage_delivery.py).
