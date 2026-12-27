# Confirm the recording at delivery

Pusher passes the conversation ID to both realtime destinations. Each outbound
attempt checks the current account and recording after acquiring a connection
slot. The destination receives the same payload as before. No flag or client
update is required.

[Metadata tests](../../../tests/unit/test_transcript_delivery.py) and
[local delivery tests](../../../testing/e2e/test_webhooks.py) cover
both destinations, retries, and responses that arrive after a state change.

Each opcode-102 frame carries only segments from its original recording.
A reconnect retains the unsent suffix in order. Without Pusher, Listen
drains integrations in order off the transcript loop, with backpressure
at 50 queued batches. Integration notifications recheck the source for
each FCM request and at the receiving socket.

Read attempts and delivery outcomes have separate counters.
`omi_live_transcript_fragments_total{destination,outcome}` counts each
segment once per destination at dispatch, including a refused batch.
A recovery after a short read contributes a single delivered result.
Only an acknowledged conversation-created send stamps delivery.
