# Python replay driver

- The runner checks case and timeline SHA-256 pins before importing fixtures.
- The A/A run changes the token seed, shifts the clock by 3,600 seconds, and
  uses one worker on the first side and three on the second.
  `run.sh --aa --tier S` covers the twelve pinned smoke cases.
- The simulator executes real batch intake, scheduler, ordered merge,
  projection partitioning and conversation planning. It models the provider
  response cache, allowance inputs, storage and publication side effects.
  The simulator supplies its own synthetic content identity and unit sizing.
- The mirror tap observes synthetic projection result and ledger transitions
  at their write boundaries. A write without a known attribution contributes
  a difference even when both sides produce it.
- Fault steps can pause a pump just before submitting audio. Other pause
  boundaries, record and WAL inputs, and relational clock cases need
  additional drivers.
- A/A uses the local equality check by default. Candidate runs require
  the shared Go comparator.

S07 emits the edge refusal for exhausted funding without a generation. S09
uses a synthetic staging URI and advances 60 days to cross the 59-day expiry
window. S06 exercises a simulated GPU receipt lookup after the scheduler
expires and reissues the lease. The local GPU path records GPU admission.
BYOK replay records the would-pay provider operation.

The contract driver runs explicit lease, heartbeat, completion replay, and
owner-scoped poll steps. The A/A clock shift changes the scheduler clock.
Capture identities remain pinned to the fixture epoch. For unsupported cases,
the runner reports the first missing hook or input contract.
`test_contract_step_drives_reference_boundary` covers the added actions.

Use `--aa --comparator /path/to/batchcompare` to run the shared comparator on
each checkpoint. The temporary right-hand stream has a Go envelope for
CLI validation. Its decision payloads come from the second Python run. The built-in A/A test also covers reordered emission and
stale lease recognition (`test_aa_compares_strict_payload_and_checks_lease_binding`).
`test_loopback_candidate_transport` exercises a sandboxed protocol peer,
including process startup, step order, checkpoints and stream collection.

`--final` snapshots the quiet Python simulator's persisted conversation and
projection state and derives paid vendor counts from recorded provider
submissions. `--aa --final` checks that snapshot under both reference schedules.
With a candidate, the driver sends the pinned PCM and requests one final
snapshot after the script. It retains edit-level decision comparison as the
default.
