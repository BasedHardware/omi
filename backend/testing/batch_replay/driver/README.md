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
- The A/A equality check is local while the Go comparator is being integrated.
  Candidate runs require the Go comparator.
