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
package `main` and its tests, so a much older or newer commit can need small fixes in `driver/`. This was only ever run
on the commit it was written on.

## How it works

| File | Holds |
| --- | --- |
| `events.go` | The synthetic recordings, every event, and the generator |
| `model.go` | The reference model and the promises: plain data, no product code |
| `search.go` | Search, transition graph and shrinking |
| `driver/` | Applies events to the real worker, with the fakes, the clock and the fault proxies |

An event reads `op:recording:piece:n:argument`. Recordings 0 and 3 are phone uploads, 1 is a live one that overlaps
0 on another device, 2 is a native one that the server seals. `idle` lets time pass while the worker does all
that is due; `tick` only moves the clock. `crash` and `lose` hit the n-th next commit on one database, before it lands
or after (`pg-after`: it landed and the answer was lost). A crash also kills the worker, and a new one starts.

After a sequence the tool lets more than a day pass, checks, sends every finished piece once more, and checks that
nothing changed. A sequence that reached a new state transition is kept and mutated later.

The clock is virtual in Go and in SQL. Timers run in real time. One seed gives the same sequences as long as each
sequence takes the same path. `-seq.runs N` stops after N sequences instead of a time.

To add an event, follow the comment on `Op` in `events.go`. To add a promise, append it to `promises` in `model.go`.

## Speed and reach

SPEEDTABLE

A transition is "session state, event, session state", where a state is which facts a session row has and how many
pieces are in which state.

## Can it find things?

Six bugs were planted in the real code, one at a time, in a scratch checkout. Each ran on three seeds for 54 seconds
with three searches at once. Five are found. The time is until the first failure, before shrinking.

| Planted bug | Found by | Seeds 1, 2, 3 | A shortest replay |
| --- | --- | --- | --- |
| A failed document write counts as published | `words-once` | 8 s, 26 s, 3 s | `up:2:0:1:gpu idle:0:0:0:61s` |
| Late words never ask for new notes | `notes-cover-words` | 3 s, 4 s, 5 s | `up:1:1:1:gpu idle:0:0:0:61m up:1:3:3:soniox` |
| A rebuild ignores the speaker a person named | `edits-survive` | no, 32 s, 36 s | `up:3:0:1:gpu idle:0:0:0:11m speaker:3:0:0:- up:3:1:1:gpu` |
| One failed piece holds back the rest of its conversation | `words-once` | no, no, 49 s | `up:1:0:1:soniox hear:1:0:0:broken up:2:0:1:soniox up:2:2:2:soniox up:1:1:1:soniox up:1:2:1:soniox` |
| A repeated upload puts a finished piece back in line | `pays-once` | 1 s, 1 s, 1 s | `up:1:2:1:modulate` |
| A paid reply is not saved before it is settled | nothing | no, no, no | |

The missed one only shows when the worker dies between the reply and its settlement, and then the model excuses a
second payment, because no document says who pays for that accident.

PLANTNOTE

## Real failures

REALFAILURES

## Which simulator could it replace?

None today. The nearest is `backend/testing/lifecycle_sim`: scripted worker deaths and lost writes on the Firestore
emulator, for the Python lifecycle. Its scenarios could become replays here once this tool drives the Python finalizer
too. `backend/testing/pipeline_sim` measures capacity over an in-memory store and `tools/replay` compares Python with
Go, so neither overlaps.

## What it cannot reach

- **Two document transactions at once.** The proxy lets one run at a time, because two can block each other in the
  emulator in real time. Lock contention between workers is not covered. Neither is more than one worker.
- **Edits on a live row.** The product refuses them until the builder made the card, so a title or speaker edit on
  recording 1 does nothing. With the builder on, an edit before the end of the sequence rarely meets its card.
- **The real edit route.** Edits go through `convwritestore`, which only tests mount today. The Python route is not driven.
- **Native recordings in the card builder.** Their Python finalizer is not driven, so recording 2 stays an ordinary row.
- **Notes of built cards.** The builder writes them and the tool does not check what they cover.
- **The Python outbox sweep.** The fake notes model plays it: it answers every request that is due.
- **Audio.** Every piece is three seconds and holds one marked phrase. Grouping by content is not tested.
- **Small races.** Four publish workers and the vendor back-off's jitter can make a rare failure not repeat.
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
