# Staged tasks Python oracle

Round 10 base `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. The live Python app records synthetic requests against the Firestore emulator. The recorder owns the response, headers, effects and operation counts in [the corpus](../../../parity/corpus/staged-tasks/).

| Route | Recorded behavior |
| --- | --- |
| GET /v1/staged-tasks | Legacy and canonical projection, terminal evidence suppression, relevance order, pagination and deletion refusal |
| POST /v1/staged-tasks/migrate | Retired acknowledgment |
| POST /v1/staged-tasks/migrate-conversation-items | Inert receipt and query validation, including the maximum cursor length |
| POST /v1/action-items/restore-legacy-conversation-items | Inert receipt and query validation |
| GET /v1/candidates | Filtered pagination, Suggested deduplication and suppression, validation, auth and deletion refusal |
| GET /v1/candidates/control | Missing, populated and malformed control records |
| GET /v1/candidates/{candidate_id} | Complete wire shape, reminder deadline precision, missing and stale records, and malformed stored records |
| POST /v1/candidates/migrate-staged | Inventory checkpoint, empty and populated pages, integer coercion and body validation |

`D1` accounts for the deletion-marker read inside each fenced snapshot. Deletion refusals exercise the shared gate and its raw read count.

The ten Candidate and staged-task mutation routes remain on Python pending Opus design approval. See the [Round 10 answer](../integration/answers/staged-tasks-integration.md).
