### Conversation deletion notices (SCA-10742)

The Python sender now waits up to five seconds for workerd to acknowledge a
conversation deletion. The previous two-second limit could interrupt workerd's
four-second authentication and enqueue window. The connect timeout stays at
one second. Only HTTP 204 acknowledges delivery.

This ships with the backend under the existing `BATCH_GO_PRIVACY_PUSH_ENABLED`
switch. An unacknowledged dispatch still leaves the purge job due for retry.
The independent Go custody notice stays due until its own reconciler receives
204. The [owner-scan switch](../conversation-lifecycle.md#conversation-deletion-owner-scan-switch)
and deletion eligibility are unchanged.

The regression in `tests/unit/test_conversation_delete_gate_wait.py` exercises
a 3.5-second acknowledgement and a timeout followed by a successful redrive.
