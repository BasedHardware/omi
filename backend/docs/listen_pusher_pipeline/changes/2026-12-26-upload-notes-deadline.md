# Bound the automatic notes attempt for personal-key uploads

[Segment uploads](../sync-and-recovery.md#from-segments-uploads-finish-in-the-finalization-job)
use one request budget. An interrupted response can follow a successful
provider request, so the upload reserves its attempt before processing.
After a timeout the saved transcript stays available for manual summarization.
A matching replay of an expired reservation settles without another model call.
When the supplied session ID already names a completed cloud recording with
the submitted words, return that recording. Matching words alone establish
no link. The personal-key marker applies only to its transcript revision.

The reservation includes a digest of the ordered words and their revision.
Settlement checks both again inside the status transaction. A proven replay
of the original upload after a server edit respects the newer revision.
An unverified prefix may be a deliberate cut. When the original is unchanged,
store different words in a separate transcript-only conversation and return
its ID with `recovered_from_session_id`. Repeated submissions of the same
words use the same ID. A client already bound to the original ID may require
a client update to accept the receipt. No second notes request is needed.

A terminal timeout queues the stored on-device transcript through the usual
realtime dispatcher. It checks current visibility, identity and content
before delivery. The normal consumer, age and deduplication rules apply.

## Coordinated rollout and rollback

Pause admission to the signed-in segment upload endpoint with a retryable
response. Drain all old upload workers, including work still running after
HTTP timeout, and their outstanding gateway requests. Reconcile ambiguous
pre-cutover attempts without automatically resubmitting them. A stale
processing row without a reservation cannot demonstrate that dispatch was
safe to repeat.

With admission paused, deploy the gateway first and then the backend.
Verify both serving revisions, the shared deadline, cancellation and replay
before reopening admission. Use the same drain and verification for rollback.
Do not split upload traffic across versions. An old gateway ignores the
deadline. An old backend can issue another provider request on each retry,
even with the new gateway. A synthetic lost response produced two requests
on two sends. Repeated sends have no fixed cap with old workers present.
Request counts do not establish billing.
