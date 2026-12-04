# Go batch migration

The first served cut covers ordinary staged sync uploads. Native record and WAL
handoff, coalescing, source reuse and BYOK owners remain on Python. The shadow
kernel has no paid port or user-document writes. See the [wire contract](../contracts/batch-go-wire.md)
and the [behavior contract](../contracts/batch.md).

## Lane ownership

| Contract | Implementer |
| --- | --- |
| Admission, ordered merge, compute, projection/completion/status decisions | K1, K2, K3 and K4 respectively |
| `Intake`, `ComputeStore`, `PaidLedger`, `Store`, `ArtifactStore`, `Erasure`, database `Clock` | K5 Postgres adapter. K6 drives intake and compute, K7 drives commit, projection and completion, and K13 drives retention and erasure. |
| `ExternalLeases` | PQ1 owns the underlying PA-2 queue primitive. K6 implements the tenant-scoped bridge and K10a exposes the GPU HTTP boundary. K10b owns the Python client. |
| `Provider`, `ComputePolicy` | K6 wires the provider and Go policy client. K10a/K10b wire dispatch authorization to Python policy with Go sealing the grant. PA-14 provides the speech adapter's caller-supplied operation ledger. |
| `AdmissionLedger`, `Ledger`, `EraseAuthority` | K8 owns fenced Firestore effects and proof reads. K11 owns the Python edge, pin and status consumer. K13 owns the synchronous erase handler and sequence. |
| `Planner` | K9a Go client and K9b Python route, contingent on the planner parity finding below. |
| `Objects` | K13 generation-matched storage adapter and erase coordination. |
| `Meter` | K12 wires serving instrumentation, R6 supplies replay counting, and K14 wires shadow counters. |
| Executable wiring, erase replay, transfer | K12 wires the serving kernel, K14 wires the isolated shadow kernel, K15 restores the erase journal, K16 adds external-cohort transfer and write-back. |

## Python planner spike

Pending source audit.
