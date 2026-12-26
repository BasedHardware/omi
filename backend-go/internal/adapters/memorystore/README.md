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

The scan reads memory_items by updated_at, then memories by updated_at and
created_at, all descending with ascending document IDs. It looks up items
for legacy candidates, then overrides for missing items. This uses point
reads even when Python groups misses into document name queries. Conversation
markers and lineage reads share the owner snapshot. The adapter applies the
4000 skip and six second bounds to both paging modes. Measure large offset
reads and partial pages before enabling the unit.

## Review queue

The generated desktop and web clients include the queue even though the
traffic sample had no requests. Keep this GET in full mode. The ranked
query needs impact, created_at and document ID descending, optionally
preceded by status equality. The sparse scan needs descending document ID,
also optionally filtered by status. The first stage reads up to two extra
pages of stale records. The compatibility scan always reads up to 100
records plus the cursor. Each page batches its canonical source lookups.

Repairs target the version read during projection. Apply ranked repairs
before looking up the rotating cursor. Apply sparse repairs before advancing
the cursor. Each read snapshot and each write adds a deletion-marker read.
A stale row can consume a read and a repair without entering the response.

## Product search

Authorization reads the global gate and then the owner's grants in a fenced
snapshot. A separate fenced snapshot reads all canonical items, collapses
aliases, then merges the legacy updated_at and created_at indexes. Each
snapshot adds a marker read unless admission already covers it. Legacy
candidates cost an item lookup, an override lookup on misses, and a
document read for survivors. Search counts matches before pagination.
Keep this unit out of production pending load tests with the deployed
list deadline, document limit and OMI_MEMORY_SEARCH_MAX_SCAN_ROWS.
