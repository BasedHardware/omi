# Listen cache and rollover

A transcript write updates only the matching cached conversation. A close notice can overlap a switch, so the old recording still finishes and only its current owner can start a successor. No new flags or wire changes.

See the [rollover emulator proofs](../../../tests/unit/test_listen_rollover_delivery.py).
