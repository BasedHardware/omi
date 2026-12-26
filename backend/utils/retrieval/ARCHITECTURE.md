# Retrieval architecture

`backend/utils/retrieval` owns the context-selection and tool-execution path for core chat.

## Flow

`graph.py` selects the chat path and streams the response. `agentic.py` owns the stable core-tool registry, tool schema conversion, and agentic execution. `chat_scope.py` builds the hard scope for an Ask from the request's `PageContext` — a conversation id and/or timezone-aware dates — and intersects it with any tool-supplied date bounds. `web_search_gate.py` re-decides the Anthropic server-side web_search offer on each agent-loop request once private tool output is in the transcript. `rag.py`, `hybrid.py`, and `safety.py` provide retrieval, ranking, and response-safety boundaries.

## Tool boundaries

The `tools/` package exposes LangChain tools with user identity supplied through `RunnableConfig`. Tools call persistence and provider code through `database/` or `tool_services/`; they do not own HTTP routes. `tool_services/` contains reusable retrieval operations shared by tools and route handlers. `tool_result_boundaries.py` and `tools/result_bounds.py` keep large provider results bounded before they reach the model.


## Invariants

- `CORE_TOOLS` remains stable and ordered so prompt-cache prefixes remain reusable.
- Tool calls receive the authenticated UID from request configuration and never infer identity from user text.
- Retrieval results are bounded before model invocation.
- An active `chat_scope` is fail-closed: conversation and search tools must not answer from outside the scoped conversation or date window, and a tool that cannot honour the scope refuses rather than falling back to searching all memory. An empty date intersection is an error, not a widened query.
- MCP and REST conversation search use title/overview keyword hits and summary vectors. Chat tools can still read an optional legacy transcript-chunk index, but new chunk writes have been removed. All paths recheck hydrated documents for access and date scope, then reconstruct bounded verbatim transcript snippets from those documents. A miss cannot prove that the user never said something because full transcript text is not consistently indexed. `scripts/backfill_transcript_chunk_vectors.py --uid` indexes one user's existing history for those readers (dry-run by default; see `docs/runbooks/transcript-chunk-backfill.md`).
- Explicit transcript recall uses `search_conversations_tool(transcript_query=...)` and the shared REST conversation-search service. `database/transcript_search.py` reads bounded owner/query/date-bound cursor pages from saved conversations; it does not depend on a vector backfill or restore the retired writer. The service renders only current authorized verbatim excerpts, and the mobile adapter registers their existing conversation citations/refs. A result cap resumes before unreturned matches; hidden rows still advance the cursor. `transcript_recall.py` supplies one instruction/evidence policy for the legacy and shaped runners: after a literal miss the model's answer is sent only when another read this turn showed it a saved record; otherwise it is withheld and replaced by a short not-found reply in the user's language, while tool continuations remain possible. See `backend/docs/transcript-recall.md` for verification and release scope.
- Screen-activity vector miss uses a bounded Firestore keyword scan (`SCREEN_ACTIVITY_KEYWORD_FALLBACK_ENABLED`, default on; `0`/`false`/`off` disables). `SCREEN_ACTIVITY_VECTORS_DISABLED_UIDS` is a temporary server-owned comma-separated UID opt-out (`*` disables vectors globally); parse it fail-closed (whitespace-only tokens ignored) until the plan/entitlement resolver owns this.
