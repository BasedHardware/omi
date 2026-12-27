# Name open recordings after a quiet minute

Serve the `conversation_v3_early_name` gateway lane first. Then roll out the task handler and
builder together, followed by both live readers and clients. The manual Finish lane is unchanged.
Keep the old mobile rule until old clients retire. The rollback switch is
`CONVERSATIONS_V3_LIVE_TITLE=off`.

Check the [contract](../conversations-v3.md#early-recording-names) with
`tests/unit/test_conversations_v3_early_name.py`, `tests/unit/test_early_name_model.py` and the live projection and contract tests.
Compare the `omi_conversations_v3_early_name_` counters for calls, estimated USD and tasks
with gateway accounting. In the tasks counter, `missed` counts recordings that had their quiet minute and ended without a name, and
`budget` counts work refused by the daily limit. Check the delay histogram separately from finished title latency.
