# Preserve later session staging for active legal holds

Bucket lifecycle cleanup cannot read Firestore holds. Once scheduled, the
[private support sweep](../../runbooks/support-api-cloud-run.md#daily-session-staging-sweep)
adds GCS temporary holds daily to later session objects in both namespaces.
A post-write authority read and retryable cleanup handle concurrent release.
Capture, upload, transcription and bucket lifecycle rules stay unchanged.

Activation requires separate writer and watchdog schedules. The fixture
`tests/unit/test_support_staging_sweep.py` covers later uploads, releases,
partial failures and missed-run tickets.
