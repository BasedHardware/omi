# Name open recordings after a quiet minute

Serve the `conversation_v3_early_name` gateway lane first. Then roll out the task handler and
builder together, followed by both live readers and clients. The manual Finish lane is unchanged.
Keep the old mobile rule until old clients retire. The rollback switch is
`CONVERSATIONS_V3_LIVE_TITLE=off`.

Check the [contract](../conversations-v3.md#early-recording-names) with
`tests/unit/test_conversations_v3_early_name.py`, `tests/unit/test_early_name_model.py` and the live projection and contract tests.
Compare the `omi_conversations_v3_early_name_` counters for calls, estimated USD and tasks
with gateway accounting. In the tasks counter, `budget` counts work refused by the daily limit. Coverage is the share of rows with
`v3_early_name.first_due` whose `first_at` came within 60 seconds of it. Check the delay histogram separately from finished title latency.

A name reads the whole conversation. A rewrite therefore waits until the talk has doubled since the last saved
name, and grown by at least 20 words. The first name is unchanged. The `backend-sync` scrape keeps the `early_name` series.
