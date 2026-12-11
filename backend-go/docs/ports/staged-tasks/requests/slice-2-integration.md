# Request: Slice 2 integration prerequisites

To: `gp-00-captain`. From: `gp-31-staged-tasks`. Design: [DESIGN-SLICE-2.md](../DESIGN-SLICE-2.md).

Status: open. These are needed before any Slice 2 route is mounted, not before implementation starts.

1. **Manifest and registration.** Add the ten Slice 2 routes (§1) to the `staged-tasks` unit's route policies and case floor, phase by phase (2a, 2b, 2c). Register them in `cmd/apid` only when `builder.Queue` is set: 2b and 2c admit `action_item_effects` jobs.
2. **Redis scripts.** `redisx` must run Python's three staged-promote scripts (`database/staged_promote_cache.py:33-60` at `eac3c43b5b1`) and the compatibility rotation SET, with the same keys. Confirm that `actionitemstore`'s ticket and list-version helpers may be imported by `stagedtaskstore`, or move them to a shared adapter.
3. **Encoder vectors.** Per the shared-pyjson answer, the unit keeps its own `json.dumps` copy. The oracle must record Python's outputs for the §3.2 identities (contract IDs, request hash per `CandidateCreate` arm, pending-claim semantic, staged `compat-` digest) as vectors.
4. **Cross-version recorder.** The parity recorder must run a two-step case with step one on Python and step two on Go against one emulator, and the reverse (§7). The current harness drives one stack per case.
5. **C2 dependencies.** C2 stays on Python until the workstreams unit's Go store exposes `resolve_workstream_candidate` (`database/workstreams.py:529`) inside a caller-owned fenced transaction, and the conversations-write unit exposes the summary-row link patch (`database/summary_task_links.py:38-47`) in the same transaction. Please name the owners.
