# User content staged draft

DESIGN: Mount owner-scoped user content under apix and use the Firestore account fence for every tenant read or write. Keep public sharing dependent on both the Redis owner lookup and the authoritative Firestore visibility. This draft is for the lane branch.

| Slice A method and path | Python source at origin/main | State and cost before retries |
| --- | --- | --- |
| POST /v1/users/analytics/memory_summary | backend/routers/users.py:903–914 | Query validation and acknowledgement. No data operations. |
| GET /v1/users/analytics/memory_summary | backend/routers/users.py:917–927, backend/database/users.py:1715–1721 | Legacy rating lookup. One document read plus owner gate. |
| POST /v1/users/analytics/chat_message | backend/routers/users.py:930–1006, backend/database/chat.py:622–645, backend/database/users.py:1729–1774, backend/utils/feedback.py:33 | Read and update the owner’s message and write reporting rows under the same fence. LangSmith delivery needs a Captain handoff. |
| POST /v1/users/desktop-usage/daily | backend/routers/users.py:2202–2287, backend/database/daily_summaries.py:55–94, backend/database/notifications.py:212–225 | One usage read and one write plus fence. Merge counters by maximum. A cache miss also reads the user and fills absent schedule defaults when seeding the timezone. |
| GET /v1/users/daily-summaries | backend/routers/users.py:2294–2309, backend/utils/daily_summary_validation.py:73, backend/utils/memory/recap_review.py:288 | Date-ordered page, skip invalid rows before offset, refresh learning refs. Reads scale with scanned rows plus learning references. |
| GET /v1/users/daily-summaries/search | backend/routers/users.py:2390–2411, backend/utils/daily_summary_search.py:12–69 | Scan up to 365 and match all folded query terms over readable fields. Refresh learning refs after filtering. |
| GET /v1/users/daily-summaries/{summary_id} | backend/routers/users.py:2414–2426 | One recap read plus fence and learning-reference reads. |
| PATCH /v1/users/daily-summaries/{summary_id}/visibility | backend/routers/users.py:2429–2444, backend/database/redis_db.py:563–575 | One recap read, one write plus fence and a Redis SET or DEL. |
| GET /v1/users/ai-profile | backend/routers/users.py:2902–2907, backend/database/users.py:3238–3255 | One fenced user read. Python caches the projection and schedules background generation. |
| PATCH /v1/users/ai-profile | backend/routers/users.py:2885–2898,2910–2921, backend/database/users.py:3258–3286 | Fenced read/modify/write plus shared cache invalidation. |
| POST /v1/users/people | backend/routers/users.py:744–763, backend/database/people.py:84–116, backend/database/person_aliases.py:347–370 | Name lookup, then conditional create and generation bump. |
| GET /v1/users/people/{person_id} | backend/routers/users.py:766–783, backend/database/users.py:1215–1232 | Fenced lookup plus learning projection and optional speech signing. |
| GET /v1/users/people | backend/routers/users.py:786–807, backend/database/users.py:1235–1236 | Fenced pages plus learning projection, optional conversation stats and speech signing. |
| PATCH /v1/users/people/{person_id}/name | backend/routers/users.py:810–818, backend/database/person_aliases.py:111–163 | Read one person, update name and bounded aliases, bump generation atomically, plus fence. |
| GET /v1/daily-summaries/{summary_id}/shared | backend/routers/users.py:2572–2610, backend/utils/other/recap_window.py:172–177 | Redis lookup then fenced document read with a public field projection. |

## Implicit state

Visibility is authoritative in Firestore. Redis routes shared reads to a candidate owner. The profile, daily counters and people generation are durable in Firestore.

## Crash and race table

| Event | Required result |
| --- | --- |
| Account deletion begins after HTTP admission | Transaction checks the marker again. Public reads conceal deleted or erased owners. |
| Older heartbeat retries after newer heartbeat | Counters retain the maximum per device and day. |
| Two edits touch separate AI profile fields | Transaction retries from the current profile and preserves untouched fields. |
| Crash after changing visibility and before Redis | A stale Redis entry cannot publish a private recap. A retry can repair missing publication. |
| Missing or stale Redis owner lookup | Shared read returns missing unless the owner lookup resolves to a currently shared recap. |
| Simultaneous people rename or creation | The person and generation change commit together. An aborted transaction repeats the reads. |
| Cancellation before commit | The request-scoped transaction refuses writes. |

## Scope boundaries

Slice B requires independent Opus DESIGN: OK. It comprises the six webhook routes at backend/routers/users.py:567,592,597,603,618,632, export at line 2726, and every DELETE route: summary, person, speech sample and profile deletion at lines 2447,821,836,2924 and `DELETE /v1/joan/{memory_id}/followup-question` at lines 882–895. The Joan route can invoke an LLM (backend/utils/llm/followup.py:29–54).

Python retains `POST /v1/users/daily-summaries`, `POST /v1/users/daily-summaries/{summary_id}/regenerate`, `POST /v1/users/ai-profile/refresh`, `POST /v1/users/ai-profile/synthesize`, and `GET` and `POST /v1/dream/runs`. Python also owns background AI profile refresh scheduling.

SECURITY-FINDING: count=2 (redacted — same private tracker as DESIGN-SLICE-B.md)
