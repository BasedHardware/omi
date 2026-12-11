# Staged tasks Python oracle

Round 10 base `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. The recorder sends synthetic requests to the live Python app against the Firestore emulator. The recorder owns the response, headers, effects and operation counts in [the corpus](../../../parity/corpus/staged-tasks/).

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

## Verification

The Go implementation and corpus were verified at `6f12290244256986168cfcc491ce4c746330e0f6`. The Python source commit is `35772bc7cfaf158a4954b4fa3ecc121d9e91b965`.

| Command | Result |
| --- | --- |
| `make parity UNIT=staged-tasks` | 1.00 (40/40), zero unexplained differences or cost overruns |
| `make parity-selftest UNIT=staged-tasks` | 176/176 detected |
| `make parity-mutate UNIT=staged-tasks` | 18/20 killed at seed 1, zero must-kill survivors |
| `make parity-rerecord UNIT=staged-tasks` | 41 files identical, zero differences |

The two survivors change the integer digit ceiling and the internal missing-Candidate error reason. All 40 cases use the recorded Python observation with the shared comparison rules.

The combined `omi-heavy` run passed build, vet, architecture checks, lint with zero issues, both emulator-backed race-test packages, and lanecheck with zero violations.
