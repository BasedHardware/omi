# Live-close Flex control replay

A persisted control-arm job keeps its control attribution and uses Standard
when the [durable finalization worker](../../listen_pusher_pipeline.mdx#replay-without-changing-listen-admission)
replays it through Cloud Tasks. This keeps the matched control free of Flex
attempts after an inline Pusher failure.

The [scoped Flex replay runbook](../../runbooks/conversation-flex-replay.md)
covers the sync worker's budget and terminal metrics. The cohort defaults off,
and Release decides when to admit a canary.
