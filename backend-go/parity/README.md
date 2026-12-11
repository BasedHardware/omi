# parity: the Go port swarm's oracle

`make parity UNIT=<unit-id>` says how close the Go draft of a unit is to the Python it
replaces. This directory holds what that number is measured against. The loop a port lane
follows is in [docs/port-lane.md](../docs/port-lane.md); this file is the reference.

| Path | What it is | Who writes it |
| --- | --- | --- |
| `units.json` | The unit registry: each unit's write scope (`go_paths`), `python_sources`, routes, rule ids, case floor | the captain only |
| `corpus/<unit>/<case>.json` | One `parity-case/v1` case: `given`, `when`, and Python's `then` | the unit's lane writes `given` and `when`; only the recorder writes `then`; only the captain writes `expect_go` |
| `corpus/<unit>/MANIFEST.json` | Case ids with their sha256, the Python commit, a digest of each `python_sources` file | the recorder |
| `corpus/<unit>/openapi.json` | The unit's slice of the Python app's OpenAPI document; each Go response is checked against it | the recorder (`openapi --unit`) |
| `normalize.json` | The closed list of differences a case may ask the comparator to excuse | the harness lane |
| `mutations.json` | The wrong answers the comparator must notice, and the operators `tools/mutate` applies to Go code | the harness lane |
| `faults/<unit>/failing/` | Fault schedules that once broke a recoverable unit, replayed on every later run | `make parity-faults` |

## How a case is measured

Python side, once (`backend-go/parity/port_goldens`): a fresh process per case runs the real
FastAPI app on the Firestore emulator with the clock frozen at `given.clock`, ids drawn from
`given.id_seed`, and every provider pointed at a stub that answers only `given.providers`
rows. It records the response, every document that changed, every outbound call in order,
and what the case cost.

Go side, every run (`tools/parity`): the runner builds `cmd/parityd`, and for each case
clears a private emulator project, seeds `given` over REST, resets the kit (clock, id seed,
Redis, meter), sends `when` over loopback, waits for background work, reads the changed
documents back over REST, and compares with `then`. The runner imports nothing from this
module, so no rewrite of the code under test can change the measurement.

A case compares the response, changed Firestore documents, ordered outbound effects, and cost.
An absent field differs from a JSON null, and null at a document path records a deletion.
Cases can opt into Redis assertions with `given.redis_observe`, a list of string keys read
after quiesce. An absent Redis key records null. Go may exceed Python's Firestore reads,
writes or deletes by up to 5%. LLM calls per lane and prompt bytes may never increase. Source mutations also use the
unmutated Go draft's per-case cost as a ceiling, with the same tolerance.

For a case that returns a signed JWT, add `access-token-digest` to its `normalize`
list and use the make recorder targets. The recorder stages the Python output in
a private directory and publishes only the SHA-256 of the full compact JWT and
the sorted header and claim key names at `/body/access_token`. Go must return a
nonempty compact JWT whose full digest and key names match. The frozen case clock
keeps timestamp claims deterministic. Claim values and signatures stay out of
the corpus and mismatch reports.

Source mutation replay runs every candidate through `parityd` first. Eligible
non-must-kill survivors include adapters, `cmd/apid/mount_*.go`, and the two
files allowlisted by `tools/mutate` for the Phone Calls plan rules and static-map
cache coordination. The runner tests the selected packages on the same local
services, first clean and then with the mutation overlay. Only a failing named
test after a clean baseline earns a `PACKAGE-TEST-KILL`. All must-kill mutants
and HTTP handlers outside the allowlist earn kills only through replay.
The gate still requires at least 80% overall and every must-kill mutant killed.

## Commands

| Command | Does | Needs |
| --- | --- | --- |
| `make parity [UNIT=] [HELD_OUT=dir] [MUTANT=overlay.json]` | The score. One `PARITY` line per unit, last on stdout | emulator, Redis (started for you) |
| `make parity-record UNIT= [CASE=]` | Writes `then` from Python | emulator, `backend/.venv` |
| `make parity-rerecord UNIT=` | Records again in reverse order into a temp dir; every byte must match | emulator, `backend/.venv` |
| `make parity-selftest UNIT=` | Detects comparator mutations in recorded and built-in cases, plus JWT changes in a separate selftest | nothing |
| `make parity-drift` | Recomputes every manifest's `python_sources` digests | nothing |
| `make parity-mutate UNIT= [SEED=]` | Up to 20 seeded mutants of the unit's Go files, each built with `go build -overlay`; appends `mutants_killed=k/n` | emulator, Redis |
| `make parity-faults UNIT= [SEED=]` | For a `recoverable` unit: one crash and one transient error per port call, redelivered; documents must equal `then`, no call repeated | emulator, Redis |
| `go run ./tools/parity lanecheck -base <ref> -head <ref> -unit <id>` | The merge check: scope, frozen paths, recorded `then`, silencers | git |
| `docs/ports/integration/ownscheck.sh wave0-cloud-harness <head> <base>` | The harness lane's merge check against `lanes.tsv` | git |
| `make cloud-doctor`, `make cloud-check` | Is this machine fit to run the loop; `make check` with every service required | |

Exit status of every parity command: 0 the check holds, 1 it found differences, 2 it could not
run or its result cannot be trusted. `make` itself answers 2 for any failure; call
`scripts/parity.sh <subcommand>` when the difference between 1 and 2 matters.

## Rules and the test for each

| Rule | Test |
| --- | --- |
| Each kind of difference is reported at its JSON Pointer; null, absent and a value are three things | `TestCompareReportsEachKindOfDifferenceAtItsPointer` |
| Number spelling, cost inside the allowance and a cheaper draft are not differences | `TestCompareAcceptsWhatIsNotADifference` |
| Outbound calls compare as a multiset, then by order | `TestCompareEffectsAsAMultisetThenByOrder` |
| A case may name only a rule from `normalize.json` | `TestNormalizeRefusesARuleThatIsNotInTheList` |
| A server timestamp is excused only inside the run's own time window | `TestServerTimeIsMaskedOnlyInsideTheRunWindow` |
| 422 wording is dropped only when both sides answer 422 for the same field and type | `TestValidationWordingIsDroppedOnlyWhenBothSidesRefuseWith422` |
| Generated ids align one to one and only where both sides put an id | `TestGeneratedIDsAlignOneToOneAndOnlyWherePlacesAgree` |
| Every comparator mutation is detected, and one the comparator would miss is reported | `TestSelftestDetectsEveryMutationOnTheSyntheticCases`, `TestSelftestReportsAMutationTheComparatorWouldMiss` |
| `mutations.json` and `normalize.json` list exactly what the code implements | `TestCommittedMutationListMatchesTheCode`, `TestLoadMutationsRefusesAListThatDoesNotMatchTheCode` |
| A Go response is held to the status, required fields and types its unit's OpenAPI slice declares; Python's own recorded responses satisfy the slice | `TestOpenAPICheckHoldsAGoResponseToTheDeclaredStatusFieldsAndTypes`, `TestRecordedPythonResponsesSatisfyTheirUnitsOpenAPISlice` |
| A lane's diff inside its unit's paths is accepted | `TestLanecheckAcceptsADiffInsideTheUnitsPaths` |
| An edited `then`, a deleted case, an added `expect_go`, a shrunk manifest, a frozen path, another unit's corpus, a skip, a silencer or a build tag is refused | `TestLanecheckRefusesEachWayOfMovingTheGoalposts` |
| The harness digest changes when a frozen file changes and only then | `TestHarnessDigestChangesWhenAFrozenFileChangesAndIgnoresUnfrozenFiles` |
| The kit's ids are the recorder's ids; a fault fires once on its call index; a crash drops the response | `TestIDsMatchThePythonRecorder`, `TestFaultFiresOnceOnItsCallIndex`, `TestCrashAbortsTheResponseAndOtherPanicsPassThrough` |
| `cmd/parityd` starts only with no credential and loopback endpoints | `TestTheKitRefusesToStartWithACredentialOrAnEndpointThatIsNotLoopback`, `TestLoopbackRefusesNamesAndOtherHosts` |
| A fault run schedules one crash and one transient error per port call, judges documents and repeated calls only, and keeps what failed | `TestSchedulesHoldOneCrashAndOneTransientPerPortCallInASeededOrder`, `TestJudgeFaultRequiresTheSameDocumentsAndNoRepeatedCall`, `TestAFailingScheduleIsSavedUnderAStableNameAndReadBack` |
| A mutation run passes only with every must-kill mutant killed and 80% overall | `TestMutantTallyPassesOnlyWithEveryMustKillKilledAndTheRateMet` |
| Mutants are valid Go, drawn in a seeded order with must-kill ones first; wording, tags and imports are never mutated; a port call is a call on a transaction or one handed the context | `TestEveryMutantOfTheSampleIsValidGoAndDiffersFromIt`, `TestOrderIsSeededAndDrawsEveryOperatorWithMustKillFirst`, `TestMustKillClassesAreAFencedWriteDeletedAndAPaidCallDuplicated`, `TestWordingTagsAndImportsAreNeverMutated`, `TestOnlyACallThatLeavesTheProcessIsAPortCall` |
