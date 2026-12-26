# Mark recordings whose time had to be replaced

V2 batch uploads now mark receipt-placed early audio and phone estimates as untrusted even when future recovery is off.
The existing pairing check uses the placed bounds. Receipt time alone cannot tell whether audio predates pairing.

[Sync admission](../sync-and-recovery.md#recent-legacy-offline-sync-admission) keeps the same filename validation,
packing, timestamps and receipt keys. Deploy the Go reader before the Python writer because older workers reject
unknown metadata. No switch changes or historical rewrites.

The synthetic route, retry and publication cases live in `backend/tests/unit/test_sync_estimated_capture.py` and the
Go session store and conversation writer tests.
