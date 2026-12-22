# Slice 1 oracle

The source lane’s parityd served R1–R5 with fixture recovery and Dream ports. The production
factory holds Slice 1 until the recovery adapter is available. Indexed edits
also require the Dream adapter and the serving Python search consumer.

| Departure | Evidence |
| --- | --- |
| D1 | All five deleting-owner cases pass. The emulator also exercises refusal by the transaction fence. |
| CW-1 | The emulator rejects a stale write precondition after a second writer commits. |
| CW-2 | All five tombstone cases return 404 with zero writes. Python records 200 and persists the edit with Home invalidation. |
| CW-5 | Ten cases create the durable index intent at four writes versus Python's three. The emulator verifies server `requested_at`, request-clock `due_at`, and rollback with the edit. App-summary edits produce no intent. |
| CW-9 | Emulator Dream fixture commit and rollback coverage. Parityd uses a no-op Dream fixture. |
| CW-10 | All five deferred cases pass. Emulator handler tests cover unavailable, ineligible, and healed outcomes, including a fresh transaction after recovery. |

The edit rotates Home's source version, clears the cached transcript projection,
and dirties the link and feed control in the same transaction. The generated-ID
rule compares the 32-hex Home and event revisions.

## Replay

Measured on `m1-mac-studio` on 2026-12-11 at 08:14 UTC with Python source
`02637f6a4fba`, harness `150508ba082e`, and integration base `f310f4d4638f`.
`make parity UNIT=conversations-write` passed 53 of 53 cases (1.00).
All cases executed with zero errors, unexplained differences, cost overruns,
uncovered rules, or stale sources.
`make parity-rerecord UNIT=conversations-write` reproduced all 53 Python
cases and the manifest byte for byte in reverse order.
`make parity-selftest UNIT=conversations-write` detected all 247 injected
differences.

Captain Round 11 pinned the ten CW-5 search intents and five CW-2 tombstone
refusals. The Python recordings remain the comparison baseline.

R1 and R2 render the row staged by the successful transaction with its
server commit time as the version. A later edit cannot change that version.
The emulator test compares every Slice 1 edit's returned version with the
stored document's Firestore update time. [Commit-time request](requests/docstore-commit-time.md)

The Python recording `conversations-write-cw-starred-clear-short-false`
starts with a starred conversation. `PATCH /v1/conversations/note/starred?starred=n`
returns HTTP 200 and clears the flag in both the response and Firestore.
The case caught the mutant that removed the `n` alias.

## Go mutation gate

`make parity-mutate UNIT=conversations-write` killed 16 of 20 mutants (80%)
with seed 1. All three must-kill mutants failed replay. They removed the
conversation write, the Home feed control write, and the search intent write.

The four survivors cover the apid-only render wiring, the `status=recording`
fallback, duplicate Redis visibility hints with the same final keys, and
duplicate warning logs.

## Build and emulator checks

`go build ./...`, `go vet ./...`, `make arch`, and `make lint` passed.
Lint reported 0 issues. Firestore emulator tests passed under
`go test -race -count=1` for `conversationwritestore`, `conversationwrites/...`,
and `docstore`. Lanecheck against `f310f4d4638f` reported 0 violations.

## Slice 1 hardening review

Reviewed the five implemented PATCH handlers against Python at
`8c06ec6afd44a89ddb303bb5491c4ba5122479a1`. The lane recorder uses
`02637f6a4fba`, the last commit on this branch touching the registered
Python sources. The review and the recorded oracle therefore have distinct
provenance.

The 17 new recordings cover R2 populated notes and timing, R4 summary
constraints and legacy flags, and R5 coercion and validation errors.
The 70-case replay compares 1,655 values. A separate malformed JSON
recording has a one-read platform difference documented in
[the gate request](requests/malformed-json-gate.md).

Title and starred use the shared pure renderer on the staged row. The
mutation response restores stored timing and model fields missing from
the detail projection. The live request guard never enters the renderer.
A failed projection aborts the transaction, including Home, Dream and
search writes. Only the successful commit supplies the response revision.

The Firestore emulator exercises concurrent disjoint edits, event replay,
malformed arrays, a tombstone inserted during recovery, and owner mismatch
before billing. A nonempty conflicting owner_uid returns 404 even if the
physical path belongs to the caller. This is stricter than Python's
path-only check. Redis visibility changes use a single script. A private
update leaves another tenant's cached mapping intact. The cache is still
a hint and same-owner calls arriving out of order can leave a stale hint.

This port includes the 70 recordings and manifest. The parity harness stays on the source lane.
All five routes remain dark with [mutation classification](requests/mutation-policy.md).
R6 through R21 in DESIGN.md are outside the implemented route set.
