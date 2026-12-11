# Slice A2: offer receipts and read ports

Design: [DESIGN-SLICE-B.md §2](../DESIGN-SLICE-B.md#2-slice-a2-read-routes).

1. **Go writing offer receipts.** Approve Go writing `review_answers` offer receipts from `GET /v1/review/items`, `GET /v2/review/items` and `GET /v1/entities/{entity_id}/page` while Python remains the only answer writer. Each offer is one `docstore.Fenced` transaction, encrypted with `crypt.Codec.Seal`. Prerequisites: golden version-fingerprint fixtures for each source kind, and emulator tests of the envelope in both directions. Until approval, these three routes stay on Python.
2. **Ports this unit needs, with an owner for each.**
   - Speaker-prompt producer.
   - Task-candidate listing with lapse and generation filters.
   - Proposal queue.
   - Spelling-context enrichment.
   - Conversation product read boundary, plus the bounded conversation page and its by-ID batch.
   - Knowledge-graph nodes and edges at the Python caps.
   - Canonical memory fetch by ID, with the default-visibility filter.
   - Directory store (space and active owner).
   - SQL cell feed, snapshot and cursor port.
3. **Snapshot signing secret.** Supply the signing secret to Go from the same source as Python (`ENCRYPTION_SECRET`, at least 32 bytes), so that page tokens interleave across runtimes. Assign an owner for this.
4. **Cost departure (optional).** Skipping a re-offer whose decoded payload, version and `offered` state are identical would save one write per eligible source per GET. It changes only the document's `update_time`. Approve or decline. Default: no departure.
5. **Recorder.** Enable the review router's item, changes, entity-page and conversation-entities routes in the Python recorder, and the Spaces router against a local cell, then record the A2 cases with raw read and write counts.
