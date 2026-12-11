# Review, entities and Spaces

Python oracle: `origin/main` at `a09850cd62db753029556299a53e7c46a9582b2a`. Go base: `cb8d679e2d48898016d15ca0f98250a8a696b72d`. Draft branch only.

| Method and path | Python | Slice | Draft |
| --- | --- | --- | --- |
| GET /v1/review/items | backend/routers/review.py:73–75 | A, offer receipt write | Python pending offer-store integration |
| POST /v1/review/items/{item_id}/answer | backend/routers/review.py:78–82 | B | Opus gate |
| GET /v2/review/items | backend/routers/review.py:85–87 | A, offer receipt write | Python pending offer-store integration |
| POST /v2/review/items/{item_id}/answer | backend/routers/review.py:90–94 | B | Opus gate |
| GET /v1/review/open-loops | backend/routers/review.py:125–152 | A | Go draft |
| POST /v1/review/open-loops/{date}/{card_id}/answer | backend/routers/review.py:155–170 | B | Opus gate |
| GET /v1/review/changes | backend/routers/review.py:173–175 | A | Python pending journal projection |
| POST /v1/review/changes/{change_id}/undo | backend/routers/review.py:178–180 | B | Opus gate |
| POST /v1/review/changes/{change_id}/redo | backend/routers/review.py:183–185 | B | Opus gate |
| GET /v1/entities?type=project | backend/routers/review.py:188–190 | A | Go draft |
| GET /v1/entities/{entity_id}/page | backend/routers/review.py:193–195 | A, conditional offer receipt write | Python pending projection and offer-store integration |
| POST /v1/entities/{entity_id}/corrections | backend/routers/review.py:198–201 | B | Opus gate |
| GET /v1/conversations/{conversation_id}/entities | backend/routers/review.py:204–206 | A | Python pending conversation and graph integration |
| GET /v1/spaces/{sid}/changes | backend/routers/spaces.py:177–193 | A | Python pending cell feed and directory ports |
| GET /v1/spaces/{sid}/snapshot | backend/routers/spaces.py:196–215 | A | Python pending cell snapshot, directory and rate admission |
| POST /v1/spaces/{sid}/mutations | backend/routers/spaces.py:218–251 | B | Opus gate |
| POST /v1/spaces/{sid}/cursors | backend/routers/spaces.py:254–275 | A, sync metadata write | Python pending cell cursor and directory ports |

## Slice A storage and implicit state

- Projects use the first 500 document IDs before filtering active workstreams by the current workflow generation. Missing row generations are zero. The control and projected scan share the owner marker snapshot. See `backend/utils/entity_pages.py:88–97` and `backend/database/task_intelligence_control.py:13–34`.
- Open loops resolve request zone, profile zone and UTC in that order. Read the producer's completed day and fall back one day only if the first document is absent. Select at most three pending records before filtering missing text. The encrypted card envelope is owner-bound ciphertext containing hex-encoded zlib JSON. See `backend/routers/review.py:134–152`, `backend/utils/open_loops/service.py:54–135` and `backend/database/open_loops.py:59–79,128–144`.
- Review GETs are not uniformly storage reads. Item listings publish a versioned receipt before returning each candidate. Entity pages may publish a same-person receipt after resolving aliases and related data. An answer reads that receipt, including the source and evidence version. Preserve the transactional refusal for applying receipts and same-version terminal receipts, including when Go lists and Python answers. See `backend/utils/review.py:147–210`, `backend/utils/entity_pages.py:273–383` and `backend/database/review_store.py:225–252`. Use a fenced offer transaction in the adapter and test both runtime directions before wiring these routes.
- Change history is a 30-day journal view. Page by descending timestamp and document ID, validate the cursor, inspect 31 physical rows, then filter the first 30 by phase and Dream eligibility. Derive the next cursor from the physical boundary. Retain encrypted decoding and the typed diff projection. See `backend/database/review_changes.py:512–574`.
- Conversation entities require the product conversation read boundary and visibility, then resolve explicit IDs, speaker assignments, workstream and graph citations. Deduplicate canonical refs, sort non-people first by casefolded name and ID, and return four. See `backend/utils/entity_pages.py:30–85,239–270`.
- Spaces uses the directory's personal-space, active-owner and serving-cell checks before each operation. The SQL cell remains authoritative for heads, floors, epochs, receipts and cursors. Feed and snapshot read against that authority. Snapshot tokens bind keyset, owner and since, with distinct admission buckets for verified continuation and start. Clients retain page one's head and restart on epoch change. Cursor acknowledgement needs the monotonic stored cursor and same-view head and epoch, including missing or tombstoned head refusal. See `backend/routers/spaces.py:40–175,177–215,254–275`.

## Slice B design for independent Claude 1 Opus review

**Gate.** Approve the ledger, receipt and owner boundaries before writing Go handlers. Keep Python as the single writer for these routes until a mixed-version migration plan is approved.

- **Undo and redo.** Resolve the owner-scoped journal key, route the record to the appropriate ledger operation, and check its 30-day window and applied phase. Dispatch memory hygiene, transcript overlays and memory edits or merges through their canonical owner operations. Generic changes compare only owned fields against the journaled before or after state. Recheck the fence and expected state in the same commit as ledger, target projection, journal transition and undo suppression. Honor exact restore semantics and missing or shredded transcript refusal. Action-item edits join their deletion fence. Preserve the Python cache invalidation and projection repair behavior with a durable post-commit handoff before cutover. See `backend/database/review_changes.py:319–502`.
- **Entity correction.** Resolve the canonical redirect under the owner, then append a direct user assertion through the knowledge ledger with entity provenance, third-party subject scope and direct-user authority. Keep the 204 contract. The Python call currently generates an action identity for each request. A stable replay identifier across clients and runtimes needs an explicit contract before changing deduplication. See `backend/utils/entity_pages.py:30–81,397–423`.
- **Item answers.** Reserve the daily slot and pin offer version plus normalized answer hash. Preserve terminal identical retry, uncertain evidence semantics, and conflict when the offered source or generation changes. Dispatch through the existing authorities for speaker assignment, task acceptance, entity merge, vocabulary and agent proposals. Release reservation only when the application is known to have failed before a side effect. See `backend/utils/review.py:213–341` and `backend/database/review_store.py:255–338`.
- **Open-loop answers.** Validate the date and card ID before accessing data. Change pending card and loop state through the existing transaction, with distinct missing and already-answered responses. See `backend/routers/review.py:155–170` and `backend/utils/open_loops/service.py:138–200`.
- **Spaces mutation.** Gate the whole endpoint. Its operation union includes patch and delete, and the cell transaction can update or delete the targeted document. Preserve receipt lookup before revision checks, timestamp versus sequence base resolution, canonical fingerprint and original revision on replay. Commit the document change, feed entry and receipt together. See `backend/models/space_sync.py:99–145` and `backend/database/cells/mutations.py:43–134`.

## Crash and race table

| Interruption or race | Required behavior before cutover |
| --- | --- |
| Account deletion, legal hold authority unavailable, or cell wipe in progress | Recheck the applicable owning fence inside the data operation. Refuse access or mutation when authority is unavailable. Return the existing retryable gate outcome. |
| Undo and redo race each other or the original edit | Serialize the journal and compare the fields owned by the change. Repeated target state is a no-op. A conflicting owned-field edit returns 409 and preserves unrelated changes. |
| Crash before commit or response lost after commit | Before commit leaves no effect. After commit recognizes the existing receipt or state transition without another edit, feed entry or charge. |
| Commit succeeds but projection refresh or cache bump fails | Resume from durable committed work and validate the owner fence at the retry. Avoid rolling back the ledger transition to repair a derived view. |
| Offer refresh races an answer | Applying receipt keeps its evidence and source. Same-version terminal receipt stays terminal. Mixed-version readers use the same stored keys and codec. |
| Worker dies after an answer side effect and before terminal receipt | Hold the applying receipt until authoritative resolution, to avoid duplicate mutation or refund. |
| Entity redirect or purge races correction | Resolve a live canonical target under the same authority used by the append, or return a conflict. Do not create an assertion for a deleted target. |
| Reused cell mutation ID or raced row revision | Identical receipt replays the original revision. Changed address, operation or fingerprint conflicts. Cursor and snapshot reads respect the current epoch and tombstone. |

## Python ownership

Search (`backend/routers/search.py`) awaits the gp-21 transcript-search request. LLM tool execution (`backend/routers/tools.py`, `backend/routers/agent_tools.py`) stays Python.
