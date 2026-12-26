# Keep eligible coverage waits reachable until signed recovery

The [one-hour custody check](../record-admission.md#durable-live-and-desktop-record-admission-dark)
could park a phone's WAL before its daily recovery probe. For selected owners,
an exact coverage miss or negative memo can return 503 `record_capture_pending`
with an HTTP-date `Retry-After` and per-recording `retry_after_seconds`.
This keeps the local copy. It neither acknowledges bytes nor starts a job.
Existing parks stay in place.

The first eligible probe is still due at the earlier of 24 hours after the
first server wait and capture day 28. Flutter checkpoints before prepare.
Unsigned retries get at most 72 hours of grace from that deadline.
A valid grant can still arrive later. Transient failures on a signed upload
stay retryable until the capture cutoff for an eligible record. Redis SET NX preserves
first waits across rebundling. The earliest deadline wins. Both extended waits
and new signed canary admissions stop when the oldest WAL file or committed
record unit reaches 29 days, whichever comes first. This leaves a staging
margin and can shorten grace to a day or less. Earlier upload limits still
apply. Without Redis evidence the capture limit still applies and prepare
cannot issue a grant. Prepare needs positive, due evidence for one exact file.

Only a capable client (`X-Omi-Wal-Coverage: 1`) with an addressable, closed
Python record, a completed canonical receipt and eligible originals qualifies.
The existing canonical check requires one to four committed same-owner units
in the current privacy generation. Coalesced records, retained custody, Go
pins, position conflicts, invalid grants and competing receipts cannot use
the exception. A conversation handoff marker triggers exact bundle lookup.
An accepted copy follows its own receipt. A distinct file can still recover
with its own signed grant after a strict miss. A grant cannot bypass the
cutoff for an eligible record, even for the first file. Exact accepted
receipts still replay after it. Listing an owner does not restrict ordinary
first-file grants outside the extension, including coalesced records,
records with more than four units and an incomplete canonical ledger.
Exhausted Firestore transaction retries and full owner or global capacity
return paced 503s during grace. Failed writes keep phone custody. A confirmed
uncovered held file stays parked. Privacy refusals and invalid originals
remain terminal.

## Operator contract for backend-sync

1. Deploy empty. Keep `RECORD_WAL_HANDOFF_ENABLED=false` and
   `RECORD_WAL_HANDOFF_SETTLE_ENABLED=true`. Keep the existing
   `SYNC_RECORD_COVERAGE_RECOVERY_PERCENT=5` prerequisite. Eligibility uses
   `cohort_bucket(uid, 'sync-record-coverage-recovery') < 5`.
   `SYNC_RECORD_COVERAGE_PRECHECK_PERCENT` controls tickets independently.
2. After separate authorization, select one eligible owner, then at most 20
   total. Bind `SYNC_RECORD_COVERAGE_RECOVERY_OWNER_KEYS` privately on
   backend-sync only. Use comma-separated lowercase SHA-256 hex digests of
   the exact authenticated UID's UTF-8 bytes (`privacy_owner_key`), without
   spaces. Unset, empty, malformed, duplicate or over-20 lists select nobody.
   Never put UIDs, digests, grants or audio in logs, metrics or source.
   Keep the same list across serving revisions. Drain a removed cohort before
   replacing it so the combined active set never exceeds 20.
3. Verify counts only. Require independent settlement and replay, zero duplicate
   work, charges, overwrites or privacy violations, 202 acceptance within two
   percentage points, in-flight p95 within 20% of baseline, pending custody
   below half capacity and oldest pending receipt under 48 hours. Stop on
   regression. Expansion beyond 20 requires a separate code review.
4. Clear the owner list to remove only the extension. Ordinary grants, accepted
   receipts, settlement and erasure retain their existing paths. Setting the
   percentage to zero would also disable ordinary new recovery admissions.

[HTTP regressions](../../../tests/unit/test_wal_retry_precheck.py) use synthetic
files, strict Firestore transactions, in-memory Redis and fake object storage.
