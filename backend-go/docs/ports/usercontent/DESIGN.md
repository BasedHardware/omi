# User content

DESIGN: The two independent apix declarations expose 15 routes in Unit and eight in SliceBUnit.
This package installs no routes. The comparison below uses backend/routers/users.py at
a4d6bca7aa414e2e053e3770e411cfd0c07fb91c. Paths are relative to /v1/users unless absolute.

## [Admission](../apix/readonly-unlock-inventory.md)

Seven owner GETs require activity hooks, including the two people reads
that can cache signed URLs. AI profile and webhook status remain mutations.
The public shared summary uses no activity hook.

The table describes handler operations separately. The legacy rating spans
two roots, so its conversation and analytics reads share one owner-fenced
snapshot. Require the stored rating UID to match the caller.

## Reads

| Route | Python lines | Behavior and D4 constraints |
| --- | --- | --- |
| GET analytics/memory_summary | 917–927 | Legacy analytics lookup. Go also requires an owned conversation and rejects a mismatched owner. |
| GET daily-summaries | 2294–2309 | Newest first, valid rows before offset. Go bounds the scan at 1,000 rows. (Python until learning references refresh in Go) |
| GET daily-summaries/search | 2390–2411 | All folded terms across readable fields, newest 365 visible recaps within 1,000 stored rows; past those, search returns the matches it found (Python reads on). (Python until learning references refresh in Go) |
| GET daily-summaries/{summary_id} | 2414–2426 | Missing yields 404, malformed yields 503. (Python until learning references refresh in Go) |
| GET /v1/daily-summaries/{summary_id}/shared | 2572–2610 | Public. Resolve Redis owner, check deletion and visibility, answer 404 when a source conversation is deleted, hidden or no longer stored (a source that an automatic merge redirected counts as the conversation it points to) and 503 when that cannot be read, project public fields and omit hourly detail. |
| GET people | 786–807 | Active people, optional conversation stats, sample signing requested by default. |
| GET people/{person_id} | 766–783 | Hide dismissed and malformed people. Sample signing defaults off. |
| GET developer/webhook/{wtype} | 593–595 | Read raw Redis setting, empty when absent. |
| POST analytics/memory_summary | 903–914 | Validate and acknowledge only. Keep separate from GET allowlists. |

Keep all three owner recap reads on Python until Go ports `refresh_recap_learning_refs` from `utils/memory/recap_review.py`.
Go returns stored references. Python resolves replacements and omissions after filtering.
People reads need the voice learning projection, scan budget behavior and GCS signer for
full parity. Go uses stored fields and returns an empty sample list when signing is requested.
Read classification alone does not establish response parity.

## Writes and side effects

| Route | Python lines | Behavior and D4 constraints |
| --- | --- | --- |
| GET ai-profile | 2902–2907 | Python may schedule background generation. Go only reads the fenced projection. Keep on Python pending scheduling. |
| GET developer/webhooks/status | 633–656 | Initializes missing Redis toggles for five types. |
| POST analytics/chat_message | 930–1006 | Update a matching message, analytics and ledger. Go fences these together, protects other owners and lacks Python's optional LangSmith submission. |
| POST desktop-usage/daily | 2260–2287 | Rate limited per owner. Merge device counters by maximum and seed absent timezone with a six-hour cache hint. Go rejects slash-containing device IDs. |
| PATCH daily-summaries/{summary_id}/visibility | 2429–2444 | Validate private/shared and check owner visibility in the write transaction. Hidden recaps return 404. Update Redis after commit. |
| DELETE daily-summaries/{summary_id} | 2447–2458 | Delete and remove matching share lookup through the injected index. |
| PATCH ai-profile | 2910–2921 | Merge non-null fields, record source and generation time, invalidate versioned cache after commit. |
| DELETE ai-profile | 2924–2928 | Remove field and invalidate configured cache. Returns 204. |
| POST people | 744–763 | Reuse active name or create a person and increment generation. |
| PATCH people/{person_id}/name | 810–818 | Update name, bounded aliases and generation. |
| POST developer/webhook/{wtype} | 568–590 | Validate target, persist raw setting, toggle and reset health for configured targets. |
| POST developer/webhook/{wtype}/disable | 598–601 | Disable without clearing URL. |
| POST developer/webhook/{wtype}/enable | 604–608 | Enable and reset health. |
| POST developer/button-event | 619–630 | Serialize per owner and device. Requires a delivery adapter for opted-in targets. |

## Implicit state

Firestore is authoritative for ownership, deletion, profiles and visibility. Redis stores the
share index, schedule hints, webhook settings and health. Configure the same profile cache
version for PATCH and DELETE as Python. Both delete routes check the destructive operation
gate. Button delivery owns retry, health and deduplication by event ID. Keep external effects
out of read-only routing. The status payload includes the nullable message field.

## Crash and race table

| Event | Result |
| --- | --- |
| Account deletion starts after admission | Fenced transactions recheck the marker. Shared reads hide deleting owners. |
| Visibility commit precedes Redis failure | A stale index cannot publish private data. Retry repairs the index. |
| Heartbeats arrive out of order | Maximum per device and day wins. |
| Concurrent profile or name edits | Transactions repeat reads on conflict. Cache invalidation is best effort after commit. |
| Button delivery fails | The client receives acknowledgement after attempted delivery. Retries use the same event ID. |
