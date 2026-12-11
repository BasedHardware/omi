# Slice B: mixed-version writer for undo, redo and corrections

Design: [DESIGN-SLICE-B.md §4](../DESIGN-SLICE-B.md#4-slice-b-undo-redo-and-corrections).

1. **Gate.** Python stays the only writer for `POST /v1/review/changes/{change_id}/undo`, `/redo` and `POST /v1/entities/{entity_id}/corrections` until this request is answered. Approve or amend the four-phase plan in §4.1. Phase 1 is a shadow planner with no writes.
2. **Ledger port owner.** Name an owner for a Go legacy-ledger append that is byte-identical to Python. It must cover the canonical commit JSON and the commit ID, the `HeadConflict` retry, the legacy privacy fences and the head payload that preserves trusted fields. Go writes nothing on the generic path without this port.
3. **Canonical memory apply and the transcript pointer.** Name the owners for the memory hygiene, memory edit and memory merge engines and for transcript overlays. Until a Go port of an engine exists, journal rows for it are routed to Python.
4. **Durable post-commit handoff.** Decide whether the search sync, transcript vector rebuild, telemetry and action-item cache bump move to a durable outbox before a Go writer exists. The design recommends yes.
5. **Correction target resolution (departure).** Approve or decline resolving the correction target inside the append's `Fenced` transaction with 409 on a concurrent redirect or purge. Python resolves outside the transaction (`entity_pages.py:421–423`). Default: no departure.
6. **MM finish compare (departure).** Approve Go comparing `revision` and `phase` on the memory-merge finish, which Python writes without a transaction (`review_memory_merges.py:173`). Default: no compare (Python parity).
7. **Correction idempotency.** Decide whether to add an `Idempotency-Key` contract (`action_id = uuid5(uid, canonical_entity_id, key)`). It needs client sign-off. Default: no change, so every request appends a new fact, as Python does today.
