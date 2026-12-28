### Rejected conversation deletion notices

When workerd answers a post-purge push with any status other than 204,
the batch worker writes the conversation's independent Go custody notice
before completing the purge. The original notice may already have cleared.
If the write fails, the purge remains owed. A timeout still follows the
[existing purge retry path](2026-12-23-conversation-delete-notice.md).

The reconciler checks legal holds and retries unanswered notices after
five minutes. Only a 204 for the current notice version clears it.
HTTP 400, 401 and 403 log at error level for operator attention.
HTTP 503 logs a transient warning. Neither log includes the response body.

This backend change keeps the existing `BATCH_GO_PRIVACY_PUSH_ENABLED`
switch. Disabling delivery leaves required notices pending. If delivery
regresses, roll back the backend image and keep the reconciler running.
The [Firestore emulator tests](../../../tests/integration/test_conversation_batch_purge_emulator.py)
cover the route, independent retry, duplicate tasks and failed writes.
