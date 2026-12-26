A failed Firestore continuation write used to leave a paid release due under its original key.
Replaying that key could charge the daily counter for another full call. The Python reconciler
now reserves the daily budget by intent step and saves the continuation in the same Redis
operation that refunds unused seconds. A failed Firestore write retries only the write.
Comparison retries keep their attempt count, including when nothing was released.

An unacknowledged settlement can be retried safely. If Redis stays unavailable, the
reconciler reports a degraded fallback and still attempts Firestore. After midnight, a pending
step must pass the new day's cap before its single reservation moves to that day.
A zero-chunk processing repeat restores the charge to the original day if its counter
still exists. New releases count against today's allowance. A genuinely lost answer still counts in full on replay.
The switch, daily limits and workerd eligibility checks are unchanged.

Scheduled reviews save the owner list and review key before releasing audio. Each owner
has a separate booking under that key. Redis settles it with the counts needed to rebuild
the page after a failed progress write. Completion is logged only after saving the next
review time.

On listing failure, correlate `go_cover_list` with `go_cover_review` to distinguish identity,
HTTP, transport and receipt errors. Completion totals separate failed attempts from owners
still unresolved. Verify a scheduled release after rollout. The synthetic retry and pagination
cases are in `tests/unit/test_go_paid_release.py`.
