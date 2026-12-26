# Chat sessions

The nine routes below were checked against Python at `a4d6bca7aa` on main. The handler, storage and response model sources match the original oracle at `a09850cd62d`. This package does not change dispatch.

| Go route | Python contract |
| --- | --- |
| POST /v2/chat-sessions | Default title, alias fields and UTC timestamps. `backend/routers/chat_sessions.py:53–55,130–135`, `backend/database/chat.py:1048–1063`. |
| GET /v2/chat-sessions | Plugin and optional star filters, newest first, offset and limit. This draft covers the cohort-off query. `chat_sessions.py:138–146`, `chat.py:1079–1110`. |
| GET /v2/chat-sessions/{session_id} | Owner lookup with legacy defaults. `chat_sessions.py:149–157`, `chat.py:878–889,1024–1045`, `backend/models/chat_session.py:22–62`. |
| PATCH /v2/chat-sessions/{session_id} | Update only supplied fields and always touch the timestamp. `chat_sessions.py:58–60,160–169`, `chat.py:1113–1130`. |
| DELETE /v2/chat-sessions/{session_id} | Idempotent session and linked-message cascade. `chat_sessions.py:172–178`, `chat.py:892–911`. |
| GET /v2/desktop/messages | Offset over visible rows, with a bounded reported-row allowance. `chat_sessions.py:215–236`, `chat.py:64–85,332–417`. |
| GET /v2/desktop/messages/reconcile | Owner- and scope-checked document cursor, ordered by timestamp and document ID, with a bounded scan. `chat_sessions.py:239–277`, `chat.py:457–542`. |
| DELETE /v2/desktop/messages | Session scope takes precedence over app scope. Each batch erases messages, adjusts existing sessions and invalidates derived context. `chat_sessions.py:280–287`, `chat.py:1449–1530`, `backend/database/chat_context_mutations.py:17–18`. |
| GET /v1/users/stats/chat-messages | Aggregate total minus reported. Legacy rows without the flag count. `chat_sessions.py:382–388`, `chat.py:545–559`. |

Python retains `POST /v2/desktop/messages` pending the write-protection decision, and `PATCH /v2/desktop/messages/{message_id}/rating` pending the analytics and feedback sinks (`chat_sessions.py:188–212,290–326`). Both generation endpoints stay in Python (`chat_sessions.py:334–379`), as do the separate LLM chat and SSE routers.

## Storage and failure boundaries

- The authenticated `apix.Call` determines the owner. Collections are `users/{uid}/chat_sessions` and `users/{uid}/messages`. The API validates wire values and the adapter owns Firestore projections. Document reads use `ReadTenant`. The chat count uses two owner-checked aggregates in one `FencedRead` snapshot because TenantReadTx has no count API. Mutations use `Fenced`. One transaction couples each cascade or clear batch to its fence.
- Session cascade leaves the header until the final batch and finalizes it in the same transaction as the final message deletes. A retry resumes from surviving rows. Message clear preserves session fields outside the counter, IDs, preview and context invalidation. A retry counts rows it removed during that request. In mixed-runtime operation, Python remains the sole writer until routing and concurrent legacy writer behavior are reviewed.
- The history adapter uses `crypt.Codec.Open` for enhanced text when a validated key is configured. `backend/database/chat.py:103–147,974–1004` and `backend/utils/encryption.py:25–98` define the existing envelope. The conversation transcript codec handles compressed JSON, while chat stores sealed UTF-8 text. Undecodable/unsupported protection or an unavailable key fails the page with a closed reason. No ciphertext fallback. History projection requiring thumbnail signing or unported nested response models also fails the page. Reported and automatic rows are filtered before projection. Message counts and deletes need no decryption.
- Default-session listing requires the messaging cohort to stay on Python until channel visibility is wired. `backend/database/channel_visibility.py:7–19` merges opt-in channel sessions before applying pagination.
- No unit-owned metric series. The shell records route and closed reason. No deployment, route selection, registry or product source changes in this lane.

SECURITY-FINDING: count=3 (redacted — see private tracker SCA-8351)

## Implicit state

The message document ID breaks timestamp ties and is the journal cursor. A full visible page advances over raw rows before model projection, so malformed rows can leave a short page with a valid continuation. A message’s existing session alias determines the counter and cache that clear updates. A legacy session can lack v2 fields. The read projection supplies defaults without rewriting storage.

## Crash and race table

| State or interleaving | Durable result |
| --- | --- |
| Create response lost after commit | A retry can create a second session because the legacy route has no idempotency key. |
| Patch races deletion | The transaction reads before updating. A missing header returns 404 and stays absent. |
| Cascade interrupted between batches | Committed message deletes survive and the header remains available for retry. The final commit removes both the final batch and the header. |
| Two clears overlap | Firestore retries contradictory reads. Each successful batch includes its deletions, generation change, and derived-context invalidation in one commit. |
| Account deletion starts during a request | The deletion marker is checked in every fenced transaction. Uncommitted reads and writes for a blocked owner fail closed. |
| Insertion before a reconcile cursor | The timestamp and document-ID cursor resumes after the same row. A removed or out-of-scope cursor returns 400. |
| History projection needs a missing dependency | The request fails without returning a partial page or advancing the caller’s cursor. |

## Read-only admission and cost

Both desktop history GETs require cache approval because Python can fill the signed thumbnail URL cache. The Go draft still gates rows requiring signing. Session and history scans stop after 5,000 physical rows and return 503 if they cannot determine the requested page. Reconciliation keeps its smaller resumable budget.
