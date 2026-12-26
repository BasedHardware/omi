# Developer API stores

`Authenticator` reads the shared Redis fence and credential cache, with Firestore as the durable authority. `Store` reads Developer projections behind the deletion gate.

| Rule | Test |
| --- | --- |
| Reject malformed bearer keys without invoking either store. | `TestMalformedKeysNeverReachEitherStore` |
| Preserve scope states through Firestore and Redis and measure the cache-hit and cache-miss costs. | `TestScopesFromFirestoreAndRedis` |
| A late marker or unreadable final marker refuses auth. Atomic fill never writes through an existing marker. | `TestRevocationAtAtomicFillAndFinalCheckpoint`, `TestRevocationBetweenWarmCacheReadAndAdmission` |
| Missing credentials cannot be recreated by the authentication update. | `TestDisappearingCredentialCannotCompleteLookup` |
| Key inventory never reveals stored secrets or another owner's credentials. | `TestCredentialMetadataDoesNotDiscloseSecretsOrOtherOwners` |
| Firebase refusal shapes match the inventory dependency. | `TestFirebaseInventoryBearerRefusals` |
| Screen cursors match Python, preserve keyset order and bind the owner and filters. | `TestScreenCursorBindsOwnerAndFilterAndKeepsTheTieBreak` |
| Memory grants require the matching Developer key. | `TestMemoryGrantIsPerKeyAndRequiresDefaultRead` |
| Recaps page over readable rows, and people reads hide dismissed entries and audio links. | `TestRecapPagingUsesReadableRowsAndPeopleDropsDismissedProfiles` |

## Card read cost

From backend/ run `PYTHONPATH=.:../backend-go .venv/bin/python ../backend-go/cmd/apid/testdata/developercards/record.py`
against a loopback emulator. The recorder starts the hermetic Python app and
measures the same window twice. The Go replay in cmd/apid counts gRPC payloads.
On six matching documents, including an empty folder lookup, cold reads/writes
are 12/1 versus Python 15/1 and warm reads/writes are 9/0 versus 14/0.
A miss stamps last_used_at. Keep both deletion checks. The gate can cache
its decision but the snapshot checks the marker again. The marker query
checks 30 IDs at once. Larger sets probe for any markers first.
There is no batching benefit on an empty page or singleton.

With warm credentials and gate, detail without transcript uses three
reads versus Python's four. Including the unnamed transcript costs three
versus five. With an owner and a contact it costs five versus six.
Both use two for a missing row. All four cases have zero writes.

TestDeveloperKeyCost measures a cold gate and a single credential. Inventory
uses three reads versus Python's two. The scope contract uses one in both.
Default key creation uses two reads versus Python's one and both write
twice. Revocation with a grant document uses four reads and two writes including
the delete. Python uses three reads for Developer and two for MCP with the
same write count. The Go transaction reads the grant and deletion marker.

Run `go test -v -count=1 ./cmd/apidreplay -run TestDeveloper` to see
reads, writes and deletes per fixture. The meters count point lookups,
skipped offsets and query results with a one-read minimum per query.
Neither includes aggregation estimates or index-entry billing. These are
emulator observations with a cold gate and seeded credentials unless
specified. Write and delete counts are asserted separately from final state.

| Successful cases | Additional Go reads relative to Python |
| --- | ---: |
| Tasks, daily summaries, folders, people, profile, screen activity | 1 |
| Calling key, warm / cold credential | 1 / 2 |
| Goals list, detail, history, create | 1 |
| Goal update / delete | 2 / 3 |
| Goal progress | −1 |

Goal update and delete first check for an existing goal before opening
the task cache ticket. Both that read and the write check deletion.

## Rollout prerequisites

Keep the Python guards for response caches, time and scan budgets,
Firebase display names, Redis name caching and legacy credential repairs.
Deep offsets read sort keys in pages of 501. Verify the production index
combinations for completed, undiscarded conversations ordered by creation
time with optional category, folder and star filters. Tasks filter by
completion and conversation with creation time bounds. Screen activity
filters by app and timestamp. Emulator success does not prove index coverage.

Use the same Firestore project and database, Firebase audience,
`REDIS_DB_HOST`, `REDIS_DB_PORT`, `REDIS_DB_PASSWORD` and
`ENCRYPTION_SECRET` as the corresponding Python readers. Verify access to
account deletion markers, key inventory, user content and memory grants.
Writes require credential, grant, goal, history and progress event access.
Check the Redis denial, quota, cache and writer ticket commands too.
Only the inventory unit can run without developer Redis admission.

## From segments

Keep both uploads on Python. The Firebase route conditionally uses
request_finalization with Cloud Tasks, then polls for the finished
conversation, retries and tombstones. BYOK or disabled dispatch uses an
inline fallback. The Developer route processes inline. Admission alone
cannot reproduce either response (backend/routers/developer.py, 2573–2774).


## Remaining Python handlers

Paths below are relative to backend/. No removal of these handlers is proposed.

| Feature | Dependency |
| --- | --- |
| Task mutations, routers/developer.py 963–1159 | Synchronous reminders after Firestore, completion and deletion hooks. The shared Go writer admits an effects job before commit in internal/adapters/actionitemstore/write.go 22–46. |
| Memory list, routers/developer.py 425 | Source-checked compatibility and canonical windows in utils/memory/memory_service.py 2973–3030. The MCP projection in internal/adapters/memorystore/mcp_page.go 297 omits developer fields. |
| Memory writes and vector lookup, routers/developer.py 503–810 | Product grants, canonical ledger, retraction, index and model work. |
| Search, routers/developer_read.py 77–143 | Relevance ranking in utils/retrieval/lexical_recall.py 234 and incomplete coverage on index failure. internal/adapters/memorystore/mcp_search.go 94 and 184 have different failure and ranking behavior. |
| Ask and conversation creation, routers/developer.py 1470 and 1752 | Retrieval, generation and inline postprocessing. |
| Conversation delete and patch, routers/developer.py 2777 and 2945 | Cascaded cleanup and restore registration in utils/conversations/lifecycle.py 809. |

## Recap fields

`summary` (recap_doc.go) is `DailySummaryResponse` (backend/models/daily_summary.py:9-106):
every declared field, null-filled, with Pydantic's lax types and defaults, and the recap refused
when a nested value has the wrong type. `TestRecapMatchesPythonModel` replays
`testdata/recap_vectors.json`; refresh it from backend-go with
`../backend/.venv/bin/python internal/adapters/devapistore/testdata/recap_record.py`.

Python's model allows extra fields, so it also returns every other stored top-level field.
Go returns these, as stored, because a developer can use them:

| Field | Writer |
| --- | --- |
| `status`, `generated_at` | `utils/other/daily_recap.py:11-15` |
| `read_contract_version`, `action_items_coverage`, `memories_learned_coverage` | `utils/llm/external_integrations.py:186-203, 545-558, 692-708` |
| `coverage_basis`, `window_basis`, `covers_until` | `utils/other/notifications.py:268-271`, `utils/other/recap_window.py:168-174`, `routers/users.py:2077` |
| `memories_learned_count` | legacy producers; withheld without a memory grant like the coverage |

It leaves out the internal ones:

| Field | Writer | Why |
| --- | --- | --- |
| `notification_delivery_completed` | `database/daily_summaries.py:345-357`, `utils/other/notifications.py:276-282` | push bookkeeping |
| `carry_conversation_ids` | `scripts/regenerate_quarantined_mixed_daily_summaries.py:342-373`; read by `utils/other/recap_window.py:115` | ids of conversations still recording, which the recap does not cover |
| `hidden`, `pre_pairing_quarantined`, `home_hidden_reason`, `pre_pairing_quarantine_expires_at`, `pre_pairing_quarantine_hold` | quarantine and hide paths | moderation state; a recap carrying a true flag is not served at all |
| anything else | — | not written by a current producer |
