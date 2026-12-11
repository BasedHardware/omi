# Canonical memory apply port (Slice 2b′ and 2c)

Opus design review is required before implementation. This file states the contract the port must keep. It is not an implementation plan for every route.

Python references (origin/main `dd00a6c55f0f`):

- `backend/database/memory_apply_store.py`: intake fence at `:98-106`, staged commit at `:2652-2708`
- `backend/utils/memory/canonical_memory_adapter.py`: user mutations from `:2790`, review resolution at `:3246`
- `backend/utils/memory/memory_service.py`
- `backend/database/legal_holds.py:455,697`
- `backend/models/memory_state_head.py:16`
- `backend/database/memory_collections.py:15-158`

## One transaction per apply

The port runs one `docstore.Fenced` (or `FencedLimited`) transaction per apply, with an explicit attempt cap.

**Reads, in order:**

1. the owner deletion marker (the fence does this);
2. `memory_state/apply_control`;
3. `memory_state/head`;
4. each target `memory_items/{id}`;
5. for a lineage operation, the lineage tail;
6. for a review resolution, the review row;
7. for a destructive operation, the destructive-gate token.

**Refusals:**

- `MemoryRolloutMode` not in {`write`, `read`}: intake paused (privacy deletes are exempt);
- head trust failure (`memory_state_head.py`): refused, never treated as empty;
- an expected `item_revision` or lineage tail that moved: rerun the whole read set, or `409` after the cap;
- a gate token that is missing or not ours: account-gate busy;
- an undecodable item or protected payload: `503`.

**Writes:**

- the new item revision (`item_revision`, `ledger_commit_id`, `ledger_sequence`, `source_*`, `account_generation`);
- the head (`ledger_sequence + 1`);
- `memory_commits/{commit_id}`;
- graph assertions;
- review rows;
- historical overrides;
- one `memory_outbox/{event_id}` row per post-commit effect.

The total stays under 500 writes. A larger batch fails with `413` before the transaction, as `CanonicalBatchMutationLimitError` does in Python.

**Idempotency.** The operation ID is the key. A replay finds `memory_operations/{operation_id}` (or the commit that carries it) and returns the committed result without writing.

## Post-commit effects become outbox rows

| Python effect (executor or inline) | Outbox kind | Consumer |
| --- | --- | --- |
| `HistoricalMemoryAdapter.cleanup` after materialization or visibility | `historical_cleanup` | memory outbox worker |
| `update_personas_async` (visibility, public batch create) | `persona_refresh` | persona worker |
| `record_memory_feedback` (review) | `memory_feedback` | feedback writer |
| `_invalidate_prompt_cache` | synchronous after commit, plus `prompt_cache_invalidate` as the retry | chat cache owner |
| Vector and graph projection | existing canonical outbox events | existing consumers |

**Open question for the review.** Which cache does the Go-served chat path read? Python clears a process-local cache. The Go port must clear whatever cache Python's chat path reads in production, or prove that none is shared.

## Destructive operations

- Acquire `explicit_memory_deletion` through the gate port. Read the token inside **every** chunk transaction.
- **Order of operations:**
  1. historical tombstone overrides;
  2. canonical tombstones;
  3. canonical projection purge;
  4. review-queue privacy purge;
  5. physical historical cleanup;
  6. override deletion;
  7. prompt-cache clear.
- Each phase writes a per-chunk receipt, keyed by the gate token, so the holder can resume.
- `DELETE /v3/memories` is a resumable job with a durable traversal bound. The HTTP handler returns `200` only once the completion receipt exists. A timeout returns the account-gate busy response and the job resumes.

## Recorder cases required before registration

These run on the emulator. Every row of the crash and race table in DESIGN-SLICE-2.md needs a case. These additional cases are also required:

- a create replay after a lost response;
- an edit-versus-edit `409`;
- a revert with the same operation ID;
- a locked item (`402`);
- a batch of 101 IDs;
- `scope=default` against a mixed tier and historical account;
- a legal hold arriving between chunks;
- intake paused while a delete still succeeds;
- a canonical review resolve racing deletion;
- a non-canonical review row returning the delegation outcome.
