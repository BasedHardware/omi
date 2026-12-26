### Sync status polling during Firestore stalls

SCA-10888 extends the [status poll budget](../sync-and-recovery.md#offline-upload-status-ownership)
to authentication so the phone gets a retry instruction before the 30-second GET timeout.
Transient transaction failures also defer recovery to the next poll. The existing zero override
disables the deadline independently of transport error handling. The backend canary should
check route 5xx counts and latency on the next health tick.
