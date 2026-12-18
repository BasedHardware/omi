# Preserve omitted topics in the daily summary

[Daily synthesis coverage](../conversations-v3.md#daily-synthesis-coverage) extends the existing
long-episode guard to short clusters and financial topics. A ten-highlight limit previously also
discarded links from later model threads. The same model response now supplies the closing list.
No extra model request or change to admission is required.

The default-on `CONVERSATIONS_V3_DAILY_RECALL` switch controls the change on the next generation.
The synthetic day cases in `tests/unit/test_conversations_surgical_daily_synthesis.py` cover
short clusters, isolated financial topics, excluded media, overflow links and rollback.
Pipeline Lab's `experiment compare` reports linked episodes and overview duration bullets separately.
