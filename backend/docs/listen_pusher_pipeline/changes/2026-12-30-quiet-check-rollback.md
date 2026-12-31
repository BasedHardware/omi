# Quiet check transaction failures

Firestore 2.20 can hide a failed transaction start behind a rollback error.
Quiet checks now skip rollback without an ID. When evaluation reports Cancelled
or ServiceUnavailable, Cloud Tasks receives the existing 409 retry response
and background reconciliation uses the generation-fenced replay backoff.
No new flag or retry loop. See `tests/unit/test_quiet_transaction_start.py`.
