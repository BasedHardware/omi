# Regional raw-live restart at 25%

[SCA-6559](https://multica.ai/issues/SCA-6559) sets new raw-live assignments to 25% on backend, Sync, Integration, Listen and Pusher. The pushd serving chart matches. Existing reservations keep their bucket and generation. WAL and retired Backfill stay unchanged.

[The revised guard](https://github.com/Git-on-my-level/omi-workspace/pull/1259) measures the failed share of regional writes. Check all four guards on every live tick and watch for route publication failures. Require at least 100 successful writes and a clean hour at 25% before a separate promotion. To stop new regional assignments, return the percentage to zero and retain both buckets and route discovery.
