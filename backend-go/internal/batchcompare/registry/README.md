# Named batch parity rules for David's approval

All 13 entries are **Proposed**. The first replay can count eligible internal
differences in the what-if column. Approval requires David's recorded decision,
the corresponding ruling tag, and the SHA-256 of the entry's normative JCS.
The loader downgrades digest drift to Proposed and refuses exact or broad
selectors that could cover strict fields.

| ID | Proposal | Condition before annotating a replay difference |
| --- | --- | --- |
| GB-01 | Scheduler state and repair are replaced by queue turns and atomic readiness | Lease exclusivity, fresh-before-backfill and owner progress |
| GB-02 | The next claim recovers an expired lease | Stable paid-operation identity, fenced stale attempts and equal terminal disposition |
| GB-03 | A completed transaction creates the successor | The fault replay retains the committed chain and terminal outcomes |
| GB-04 | Projection receipt and continuation replace the outbox repair loop | Checkpoint parity and exactly-once projection or an explicit hold |
| GB-05 | Construct a contiguous owner chain in Postgres | Chain audit finds no gap and strict ordered commits agree |
| GB-06 | Prepare inert rows, pin a receipt, then activate all siblings | No partial readiness or dual writers. The transient client status exception needs a separate ruling and stays strict here |
| GB-07 | Erase through locks and retain the ordering edge | End-state evidence has zero rows and objects in scope and order stays equal |
| GB-08 | Row locks and authority reads eliminate contention and cache artifacts | Injected conflicts preserve decisions, final writes and effects |
| GB-09 | Fallback retry-backoff curve | Equal attempts and terminal disposition, with exact paid parity |
| GB-10 | Deferred server-side unit sizing | Upload-grain coverage witness with strict parity. Changing strict comparison grain remains outside this registry |
| GB-11 | Deferred silence shortcut | Equal zero speech bound to the same audio and no Python transcript words. Paid calls remain strict |
| PB-01 | Route-independent allowance hold | Funded release proof for provider and GPU paths. Client status remains strict |
| PB-02 | Read privacy authority at write time | Go refuses after revocation and Python saw stale authority. A different user-visible edit remains strict |

Each rule has a positive pair, a strict-violation twin and a wrong-side or
near-match pair in `testdata/<id>.json`. `TestRegistryCompleteness` runs all
three, and `TestApprovedRuleDigests` also tests the strict twin with a
synthetic approval. `TestLoaderRefusesStrictMatch` covers the strict guard.
The replay case names in the rule entries are the cases the corpus lane needs
to drive against the real implementations.

Rules require the same complete Go-owned handoff on both sides, recorded in
`evidence.provenance` as `{"engine":"go","handoff":"<epoch>","complete":true}`.
Scenario-level checks that need harness-wide observations use the named
invariant under the corresponding `evidence.go` or `evidence.python`
object. GB-07 uses integer `remaining_rows` and `remaining_objects`
instead. Missing provenance or a missing scenario witness leaves the
difference open. `TestIncompleteProvenanceRefusesRule` exercises the gate.
