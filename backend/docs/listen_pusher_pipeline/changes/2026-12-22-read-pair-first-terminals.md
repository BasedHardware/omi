## SCA-10404 · First terminals for the [offline read pair](2026-12-22-firestore-read-pair.md)

A conversation tombstone or a source deletion counts as `deleted`, including a
source-deleted partial. The client result and ledger status keep their original values.

The first committed partial counts each original receipt in the merged manifest.
An upgrade still completes the original rows but adds no observations. Direct
completion uses the original intake clocks. Only with the offline pair enabled
does the existing manifest write carry each member’s `accepted_at` for partials.
Older manifests without clocks contribute one `clock="missing"` per original
and no latency. Treat these as measurement gaps. Never substitute the merge time.

Allocation remains zero. No new storage operation, label or rollout switch.
The strict transaction tests in `tests/unit/test_firestore_read_pair_projection.py`
cover publication, retries, upgrades and replay. Go terminals still require independent evidence.
