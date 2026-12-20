# Background notes Flex (SCA-9633)

Production inline finalization missed the Cloud Tasks budget. Listen now marks
server silence rollovers on [opcode 104](../conversation-lifecycle.md#21-durable-finalization-ownership).
Deploy the gateway first, then Pusher before listen. Old peers omit or ignore
the optional field. The durable claim, close trigger and keyed notes fence stay
unchanged. Automatic sync outbox notes also qualify at the notes step.

The [replay runbook](../../runbooks/conversation-flex-replay.md) covers the
gateway switches and V3 summary reserve. See `test_conversation_notes_flex.py`
for SDK headers, tool payload parity and deadline coverage.
