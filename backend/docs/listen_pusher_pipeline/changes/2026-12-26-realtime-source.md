# Confirm the recording at delivery

Pusher passes the conversation ID to both realtime destinations. Each outbound
attempt checks the current account and recording after acquiring a connection
slot. The destination receives the same payload as before. No flag or client
update is required.

[Metadata tests](../../../tests/unit/test_transcript_delivery.py) and
[local delivery tests](../../../testing/e2e/test_webhooks.py) cover
both destinations, retries, and responses that arrive after a state change.
