# Retry forbidden live staging cleanup after publication

After sealing [cap-held live audio](../entitlement-and-caps.md#cap-held-live-audio-and-durable-redrive),
a storage 403 leaves the blocked fragment or obsolete composite in place.
The remaining cleanup continues. The rotating sweep retries from the saved
fragment claims, including rows that lost every claim. No new flag or permission
is required to defer cleanup. The worker never releases a storage hold.

The seal and retry tests in `tests/unit/test_cap_publication_retry.py` cover
blocked fragments, partial claim loss and superseded rows.
