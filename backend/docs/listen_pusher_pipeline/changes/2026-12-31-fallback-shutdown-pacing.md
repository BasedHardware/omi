## Listen shutdown fallback pacing

The Python transcript writer used to sleep 50 ms before each fallback attempt during shutdown. Even when storage was healthy, that delay could leave queued speech unsaved at the close deadline.

The writer now pauses before each group of up to 16 successful fallback writes. It yields to the event loop between writes and still checks ordinary speech and photos every turn. Failure or a turn with no eligible fallback restores the pause. The existing retry clocks, queue limits and supervisor deadline apply. The writer checks for deletion after reading the owner, after a fallback attempt and before writing photos. A write already dispatched can still commit. A confirmed fallback leaves the queue, while a failed attempt or lost reply stays pending. Ordinary speech and photos stay queued when deletion blocks the rest of the turn.

Legacy, v2 and fallback callers count confirmed writes before stopping. After a deletion block they skip new client updates, deletion events, integrations, translation and speaker processing. A block during delivery stops the next operation.

The synthetic deadline and lost-reply cases are in `backend/tests/unit/test_listen_fallback_shutdown.py`. This scheduling change adds no flag or storage. At saturation the legacy queue evicts the oldest waiting segment and v2 refuses a batch that cannot fit across both queues. Unconfirmed speech left in memory at teardown has no durable handoff here.
