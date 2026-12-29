# Webhook delivery checks

Python checks the account immediately before each developer webhook or voice prompt POST, including
retries and alternate addresses. Conversation, day summary, button and voice events use fresh reads.
[Live transcript and audio delivery](../live-listen.md#demand-driven-live-provider-lane) can use the
cached status per update or chunk. Each check has a one-second timeout. Voice prompt checks
do not consume the receiver's timeout, which covers all addresses together.

A blocked account stops delivery and queueing. An unavailable check uses the remaining retries and
preserves any earlier endpoint result. Before writing a failed event to the queue, Python checks again
with a fresh read. If that read fails, the queue still keeps delivery metadata and a source ID when
available, without the event body. This also applies to conversations skipped by an open circuit.
The daily summary job can stop retries before queueing when its webhook budget expires (20 seconds by default).

If only the checks fail, a hosted prompt can be resent without a push or receiver failure. A prompt
that may have arrived stays unconfirmed. Developer prompts remain available for pickup.
There is no new flag or payload change.

See the [delivery](../../../tests/unit/test_webhook_delivery_pinning.py),
[hosted agent](../../../tests/unit/test_button_agents.py) and [voice inbox](../../../tests/unit/test_voice_inbox.py) tests.
