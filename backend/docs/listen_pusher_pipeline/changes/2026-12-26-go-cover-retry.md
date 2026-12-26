A failed Firestore continuation write used to leave a paid release due under its original key.
Replaying that key could charge the daily counter for another full call. The Python reconciler
now remembers the continuation time in Redis and retries the write alone. For a
`retry_comparison` receipt, even with zero released, it also saves the attempt count
so the next step retains its backoff. A failed cache write reports a degraded fallback
and still attempts Firestore. If both fail, a retry can count the release again. The switch, daily
limits and workerd eligibility checks are unchanged.

On listing failure, correlate `go_cover_list` with `go_cover_review` to distinguish identity,
HTTP, transport and receipt errors. Completion totals separate failed attempts from owners
still unresolved. Verify a scheduled release after rollout. The synthetic retry and pagination
cases are in `tests/unit/test_go_paid_release.py`.
