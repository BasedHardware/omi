# Memory review store

| Rule | Test |
| --- | --- |
| MEMORIES-REVIEW-DETAIL checks the queue row and its canonical source under one owner fence. | `TestReviewDetailFence` |
| Canonical source authority requires a valid persisted MemoryItem and valid embedded evidence. | `TestDecodeReviewSource` |

## Ledger history

`TestMemoryHistoryPython` in cmd/apidreplay covers legacy-only owners, rejected
and migrated rows, restricted, locked and deleted sources, and pagination.
The scan uses updated_at descending then document ID ascending. Keep the
501st row as the sentinel. Offset applies to eligible rows before checking
conversation markers. The marker reads and page share the deletion snapshot.
MEMORY_V3_CURSOR_SECRET and MEMORY_V3_CURSOR_TTL_SECONDS govern continuation.
OMI_LIST_READ_MAX_DOCUMENTS and OMI_LIST_READ_BUDGET_SECONDS apply to the
provider scan and marker verification. Only a decoded position can be signed.
When the history prefix has linked sources that no longer fit, the endpoint
returns 503. TestMemoryHistoryPython covers these boundaries.

## Mixed list

Use ENCRYPTION_SECRET for legacy enhanced content and the ledger cursor
configuration for signed mixed pages. FIRESTORE_READ_LEVERS selects the
memory_list_index_window cohort. MEMORY_UNDECIDED_VISIBLE controls review
archive projection. The list adapter shares OMI_MEMORY_READ_RETRY_BURST
across owners. A missing cursor key uses one attempt for the first page
and another for offset fallback. The process allowance covers memory-list
and memory-search. Python also shares it across other read operations and retries
transient store errors before opening an operation circuit.

TestMemoryListPython checks signed owner and admin requests, mixed indexed
pages and historical document IDs. MEMORY_OWN_SENSITIVE_ENABLED defaults
on for signed owners who explicitly request the view. TestOwnerText and
TestOwnerTopicGuesses cover its multilingual text rules. With
OMI_INDEXED_LIST_READS_ENABLED, pending and processed reads share the
same position and merge before pagination. Explicit archive reads use
the unfiltered ordering.

The scan reads memory_items by updated_at, then memories by updated_at and
created_at, all descending with ascending document IDs. It looks up items
for legacy candidates, then overrides for missing items. This uses point
reads even when Python groups misses into document name queries. Conversation
markers and lineage reads share the owner snapshot. Cursor reads allow 4000
skips. Offset reads cap raw canonical rows at the larger of 4000 and the
requested window, up to 5000. Each historical ordering can scan 2000
extra rows for hidden entries. Both modes have a six second deadline. Measure large offset
reads and partial pages before enabling the unit.

## Product search

Authorization reads the global gate and then the owner's grants in a fenced
snapshot. A separate fenced snapshot reads all canonical items, collapses
aliases, then merges the legacy updated_at and created_at indexes. Each
snapshot adds a marker read unless admission already covers it. Legacy
candidates cost an item lookup, an override lookup on misses, and a
document read for survivors. Search counts matches before pagination.
Keep this unit out of production pending load tests with the deployed
list deadline, document limit and OMI_MEMORY_SEARCH_MAX_SCAN_ROWS.
