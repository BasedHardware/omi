# Finish the regional receipt query before media checks

[Audio custody and playback](../audio-custody-and-playback.md) keeps the same
regional route, generation and digest requirements. Discovery now collects
only the receipts from the bounded Firestore query before checking objects.
Slow media reads previously consumed the stream deadline. An interrupted
stream now raises its original error before any partial result is used.

There are no new flags or data migrations. Pending recordings retry through
the existing drain. After deployment check admission retries, processing units
for the affected recordings, and inventory limits. Reverting this change
restores the old read order without changing stored data.

Regression coverage lives in [test_raw_live_receipt_stream.py](../../../tests/unit/test_raw_live_receipt_stream.py).
