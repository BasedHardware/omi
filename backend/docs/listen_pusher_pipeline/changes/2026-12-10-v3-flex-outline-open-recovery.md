# V3 outline recovery on recording detail open

With scoped outline Flex enabled, a terminal timeout can leave a completed conversation with a deterministic outline and no cached model result. An explicit recording-detail GET can serve the stored row and schedule Standard recovery even with summary first-open gating off. The summary stream can also initiate recovery when the client opens it directly.

The builder rechecks the row under its lease, caches the successful outline, clears the failure on the existing conversation, and rearms notes. If the builder is still recovering, the stream serves the stored fallback and keeps the outline failure available for retry. Passive detail, polling, and MCP reads do not request promotion.

See the [recording-derived conversations contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3) and the [conversation Flex replay runbook](../../runbooks/conversation-flex-replay.md).
