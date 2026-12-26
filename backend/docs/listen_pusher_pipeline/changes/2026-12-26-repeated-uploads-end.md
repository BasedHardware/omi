# Bound repeated segment uploads

[Upload contract](../sync-and-recovery.md#from-segments-uploads-finish-in-the-finalization-job)

A signed-in Mac retries a recording until the server acknowledges its session. A slow inline notes call used to keep
running after the HTTP wait ended. The next retry could start another call after the first one failed.

For an upload using a personal language model key, preparation, queueing and processing share the HTTP wait. A repeatable upload
has 20 seconds. The worker reserves the last second for settling its row. Notes use a single model attempt with no
SDK retry, agent expansion, repair, rerouting or second call for a preferred template. The local asynchronous request is cancelled at the deadline.
Cancellation cannot recall an upstream request already received by a provider. Managed notes, speech-only keys,
explicit Reprocess and the developer API keep their existing limits.

The same transaction that admits processing reserves the attempt before dispatch. An unused reservation
is released if the budget runs out before processing starts. If the worker crashes or cannot save the result,
a matching repeat after the lease expires settles the reservation without another model call. This can leave
a transcript without notes even when the crash happened before the provider received the request.

After a timeout or a typed key refusal, the worker completes only the admission it owns. Other transient failures
allow up to five attempts. The failing request retains its error response. A matching repeat sees the saved recording
with its transcript and no generated notes. Reprocess remains available. A key rejection can trigger the existing
notification, throttled for 24 hours per account, provider and reason.

Live reconnect recovery skips recent personal-key claims for a day. Managed deferred uploads keep first-open
enrichment. A deferred personal-key repeat checks the session, ordered words, lock, job completion and document
revision before clearing first-open enrichment. A matching completed discard stays discarded and is acknowledged
without generating notes. An active job, changed revision, or different or additional words keep the request retryable.
The transcript-only marker prevents later screen evidence from starting notes. A timeout on a personal model key
during first-open enrichment also leaves automatic enrichment off.
