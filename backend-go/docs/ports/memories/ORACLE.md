# Memories oracle status

No Go routes are registered. No cases were recorded or compared. The pilot fixture still serves only its existing harness role.

| Candidate | Python document reads | Draft document reads |
| --- | --- | --- |
| Review detail | One queue row and up to one source item | Zero. Proposed fence adds one marker read to the comparisons. |
| Released list | Request-budgeted canonical and historical reads | Zero |
| Canonical writes | Depends on lineage, apply, repair and touched collections | Zero |

Before mounting review detail, record fixture cases for absent rows, legacy rows, canonical source version changes, malformed sources, owner deletion and all released review states. Before adopting any write route, assert memory, ledger and outbox state together. Exercise edit versus apply and delete-all versus new extraction against the emulator, then remove an outbox or ledger write in a scratch copy and confirm the oracle fails. No mutation run applies to this draft.
