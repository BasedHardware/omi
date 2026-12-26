# Keep the early session conflict response outside the rollover sample

The [rollover probe](../../runbooks/record-wal-rollover-probe.md) stays off by default. When enabled,
a proven session mismatch with a binding and one eligible file uses the keyed content ID before deciding
whether to stage the upload. The multipart stream is rewound after hashing. An unselected upload keeps
the same 409 and ten Firestore reads in the [route test](../../../tests/unit/test_early_session_conflict.py).
A failed selection also preserves that refusal.

The [comparison test](../../../tests/unit/test_record_wal_rollover.py) covers a staged file read error.
It counts as `unknown`. Malformed audio still counts as `unsupported`. Admission, receipts and ownership
checks are unchanged.
