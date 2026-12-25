# seqsearch

Finds bugs that need an unlucky order of ordinary events between a recording and its card. It generates sequences of
events, applies them to the real code, checks plain promises about what a person can see once everything is quiet, and
shrinks a failure to its shortest replay.

Real: the session worker's intake, session store, GPU and vendor paths, publication, notes dispatch and passes, on a
real PostgreSQL and the Firestore emulator, and optionally the Python card builder on the result. Fake: the
transcribers, the voice service, the notes model, object storage, the task queue and the clock.

## Run it

You need Go, PostgreSQL 16 and `firebase-tools`. From `backend-go/`:

```bash
# Search for 5 minutes from seed 1, with 4 jobs on seeds 1 to 4
./scripts/with-postgres.sh ./scripts/with-firestore.sh tools/seqsearch/run.sh -m 5 -s 1 -j 4

# Replay one sequence and show every step
./scripts/with-postgres.sh ./scripts/with-firestore.sh tools/seqsearch/run.sh -r "up:1:0:1:gpu idle:0:0:0:61m"
```

Nothing leaves the machine: every outside address goes to a fake or to a closed local port.

It exits with an error when a promise broke. PostgreSQL refuses to run as root; start one as another user and set
`TEST_DATABASE_URL`, and `with-postgres.sh` uses that one.

With the Python card builder, which also needs `backend/.venv` and a local `redis-server --databases 256`:

```bash
OMI_PIPELINE_LAB_REDIS=127.0.0.1:6379 ./scripts/with-postgres.sh ./scripts/with-firestore.sh \
  tools/seqsearch/run.sh -m 5 -- -seq.python "$PWD/../backend/.venv/bin/python"
```

**Another commit.** Copy `tools/seqsearch` into a checkout of it, plus
`backend/testing/pipeline_lab/scenario/builder_loop.py` for the builder, and run the same command. `run.sh` adds the
driver to `cmd/workerd` as test files through a build overlay, so no product file changes. It uses names inside
package `main` and its tests, so a much older or newer commit can need small fixes in `testdata/driver/`. This
was only ever run on the commit it was written on.

## How it works

| File | Holds |
| --- | --- |
| `events.go` | The synthetic recordings, every event, and the generator |
| `model.go` | The reference model and the promises: plain data, no product code |
| `search.go` | Search, transition graph and shrinking |
| `testdata/driver/` | Applies events to the real worker, with the fakes, the clock and the fault proxies |

An event reads `op:recording:piece:n:argument`. Recordings 0 and 3 are phone uploads, 1 is a live one that overlaps
0 on another device, 2 is a native one that the server seals. `idle` lets time pass while the worker does all
that is due; `tick` only moves the clock. `crash` and `lose` hit the n-th next commit on one database, before it lands
or after (`pg-after`: it landed and the answer was lost). A crash also kills the worker, and a new one starts.

After a sequence the tool lets more than a day pass, checks, sends every finished piece once more, and checks that
nothing changed. A sequence that reached a new state transition is kept and mutated later.

Three things differ from production in this one test binary: the clock is virtual in Go and in SQL (timers stay real),
one session is published at a time instead of four, and SQL's `random()`, which spreads the vendor back-off, is fixed.
They make a seed repeat. Of two seeds that each ran 120 sequences twice, one repeated exactly and the other differed in
one late transition. `-seq.runs N` stops after N sequences instead of a time, which a repeat needs.

`driver/` sits under `testdata` because it is not a package of its own: it compiles only as part of `cmd/workerd`'s
tests. So `make arch` and `make lint` do not read it. Run by hand on its real place, `archcheck` finds one broken rule: it
uses the raw Firestore client and wire types, for the fake voice service and the fault proxy. It was never linted, because
the linter cannot see the overlay.

To add an event, follow the comment on `Op` in `events.go`. To add a promise, append it to `promises` in `model.go`.

## Speed and reach

Measured on 4 cores, shrinking included:

| | Go path | With the card builder |
| --- | --- | --- |
| Jobs and time | 4 jobs, 5 minutes | 3 jobs, 2 minutes |
| Sequences per minute, all jobs | 330 | 130 |
| Sequences per job | 396 to 442 | 78 to 96 |
| States per job | 246 to 296 | 90 to 98 |
| Transitions per job | 427 to 501 | 124 to 129 |

Transitions were still growing when these runs ended.

A transition is "session state, event, session state", where a state is which facts a session row has and how many
pieces are in which state.

## Can it find things?

Six bugs were planted in the real code, one at a time, in a scratch checkout. Five are found. The time is until the
first failure that the bug caused, before shrinking. "Short" is seeds 1, 2 and 3 for 54 seconds each. "Long" is four jobs,
seeds 1 to 4, for 4 minutes.

| Planted bug | Broken promise | Short | Long | A shortest replay |
| --- | --- | --- | --- | --- |
| A failed document write counts as published | `words-once` | 8 s, 25 s, 3 s | | `up:2:0:1:gpu idle:0:0:0:61s` |
| Late words never ask for new notes | `notes-cover-words` | 3 s, 4 s, 4 s | | `up:1:1:1:gpu idle:0:0:0:61m up:1:3:3:soniox` |
| A repeated upload puts a finished piece back in line | `pays-once` | 1 s, 1 s, 1 s | | `up:1:2:1:modulate` |
| A rebuild ignores the speaker a person named | `edits-survive` | no, 6 s, no | 1m26s, 7 s, 44 s, no | `up:3:1:1:modulate idle:0:0:0:61m up:3:0:1:soniox speaker:3:1:0:-` |
| One failed piece holds back the rest of its conversation | `words-once` | no, no, no | no, 1m39s, no, 2m45s | `up:3:1:1:modulate hear:3:1:0:broken up:3:0:3:gpu` |
| A paid reply is not saved before it is settled | none | no, no, no | | |

The missed one only shows when the worker dies between the reply and its settlement. The model then excuses a second
payment, because no document says who pays for that accident.

Each of the five replays passes on the unchanged code. No bug was planted in the Python card builder, so nothing shows
yet that the tool finds bugs there.

## Real failures

**Late words of a native recording never reach its notes.** Reproduces every time; found by most runs of a few minutes.

```
close:2:0:0:- up:2:2:1:modulate idle:0:0:0:25h up:2:1:1:modulate
```

A native recording ends, one piece is transcribed, the notes are made, and then another piece of it arrives. The piece is
accepted, paid for and shown in the transcript. Nobody asks for notes again, so they stay about the older words.
`reopenSummary` in `internal/adapters/sessionstore/summary.go` returns early for every kind but an external upload. The
document side only plans notes for a conversation that has none. Sending a newer Finish with the late piece, as
the server would, changes nothing: that clears `finished_at` and not `summary_at`. No Python code was found that asks again.

Sure: the code does this, and neither the fakes nor the clock cause it. Not sure: whether it is meant. The store's README
promises new notes for an *uploaded* conversation and says nothing about a native one. For
recordings that the card builder owns, the builder writes the notes, and this tool does not check those.

Nothing else failed. Four more failures during development were mistakes in the model or the fakes and were fixed there: a
line kept on purpose after a speaker edit, a shared failure blamed on each piece, a finished card that kept
provisional lines, and a live row without the fields that wake the builder.

## Which simulator could it replace?

None today. The nearest is `backend/testing/lifecycle_sim`: scripted worker deaths and lost writes on the Firestore
emulator, for the Python lifecycle. Its scenarios could become replays here once this tool drives the Python finalizer
too. `backend/testing/pipeline_sim` measures capacity over an in-memory store and `tools/replay` compares Python with
Go, so neither overlaps.

## What it cannot reach

- **Two document transactions at once.** The proxy lets one run at a time, because two can block each other in the
  emulator in real time. Lock contention between workers is not covered. Neither are two workers, or
  the four parallel publishers.
- **Edits on a live row.** The product refuses them until the builder made the card, so a title or speaker edit on
  recording 1 does nothing. With the builder on, an edit before the end of the sequence rarely meets its card.
- **The real edit route.** Edits go through `convwritestore`, which only tests mount today. The Python route is not driven.
- **Native recordings in the card builder.** Their Python finalizer is not driven, so recording 2 stays an ordinary row.
- **Notes of built cards.** The builder writes them and the tool does not check what they cover.
- **The Python outbox sweep.** The fake notes model plays it: it answers every request that is due.
- **Audio.** Every piece is three seconds and holds one marked phrase. Grouping by content is not tested.
- **Failures hidden by another.** A search reports each kind of failure once and shrinks to the shortest order that
  still shows that kind, which can be another cause.

Deletion, account removal, consent and access are left out on purpose.

## Promises left out because the rule is unclear

- What a live recording shows when its transcriber found no words: the provisional ones or none.
- Which text wins on a line whose speaker a person named while it was provisional. The code keeps the line on
  purpose, so the model accepts either.
- What the notes owe after the fifth late request, when the store stops asking. The model does not excuse it, so a
  sequence with six late uploads hours apart would be a false alarm.
- Whether a piece may be paid for twice after a crash. The model allows it after any fault.
- Whether one failed piece may mark the whole upload as failed. The model does not blame a single piece for it.
