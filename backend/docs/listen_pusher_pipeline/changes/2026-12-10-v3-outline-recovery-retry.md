# Retry a scoped outline recovery after a busy builder

If the builder lease is busy when a user explicitly opens a failed outline, the stored fallback can be served while a named builder task retries that conversation. The task waits for the current lease holder, then checks that the conversation still has a recoverable outline failure before making a Standard call.

A scoped open keeps reusable cache entries outside its conversation even if its own retry falls back again. The existing cache size and lease fences still apply.

See the [recording-derived conversations contract](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3).
