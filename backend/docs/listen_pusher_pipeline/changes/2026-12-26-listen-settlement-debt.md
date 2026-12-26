# Restore a missed playback marker when a Listen writer drains

A pack can reach storage and then exhaust its retries while queueing playback metadata.
Under the existing [projection switch](../audio-custody-and-playback.md#durable-playback-projection-rebuild-debt),
Python Listen gives that marker one more chance in the writer's settlement transaction.
An acknowledged marker followed by a different failure needs no retry. A later receipt can
still require a marker even when an earlier request completes out of order.

Only a successful commit increments `omi_fallback_total` with `component="audio_custody"`,
`from_mode="listen_projection"` and `to_mode="writer_settlement"`. The change adds no
storage reads on normal settlement, no historical scan and no change to playback permissions.
Revert this patch to remove the retry without changing outstanding markers.

The [unit cases](../../../tests/unit/test_listen_settle_projection.py) exercise the receipt
and refusal paths. The [Firestore harness](../../../scripts/listen_lifecycle_emulator_test.py)
checks transaction abort, a repeated settlement and a stale consumer.
