# Bounded recording upload waits

[SCA-3376 and SCA-9435](../record-admission.md) add a one-hour deadline to unresolved record custody checks. Both multipart endpoints supply Retry-After even on dependency failures. Capture time only selects the recovery path. It cannot authorize a new owner. Existing production handoff pins remain unchanged. Unproven uploads stay on the phone. Recording waits use an HTTP-date to preserve legacy integer-only cooldown behavior. Older clients can retry a 409, so mobile parking is a separate release.

Enabled by default. Revert to roll back. See [custody contract tests](../../../tests/unit/test_upload_retry_contract.py).
