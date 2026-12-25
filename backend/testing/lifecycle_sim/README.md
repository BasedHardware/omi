# Lifecycle simulator

One command follows invented recordings from the pendant to Home. It runs the real code, breaks things on the way, and
asks for every second of speech: did it end as text, with a speaker, playable audio and a card on Home, or with a
reason why not?

```bash
bash backend/testing/lifecycle_sim/run.sh                       # about five minutes, for a pull request
bash backend/testing/lifecycle_sim/run.sh --night               # four hours of seeds no night had before
bash backend/testing/lifecycle_sim/run.sh --plan '{"seed": 7}'  # one journey again
bash backend/testing/lifecycle_sim/run.sh --scenarios-only      # the fixed scenarios below; no Go, no Postgres
```

It needs Go, Java, the Firebase CLI and `redis-server`. Postgres is found or started by `backend-go/scripts/with-postgres.sh`; it does
not start as root, so set `TEST_DATABASE_URL` there. No provider or cloud access is allowed.

## Journeys

A journey is one invented person with one to three recordings (`journey.py`). A second of speech is one invented word
that says which recording and second it is, and the sound carries the same code, so text and audio can both be checked
second by second (`recordings.py`).

| Real | Stands in |
|---|---|
| Intake, live, finalizer, projection, conversations v3, Home and playback routes; Python Batch's worker loop | Speech recognition and diarization, which read the code in the sound |
| Go Batch: `workerd` built from this tree, with its own passes (`backend-go/cmd/workerd/recording_bench_serve_test.go`) | Cloud Storage and Cloud Tasks for Go (`google_stub.py`) |
| Firestore emulator, Postgres, a Redis server | Local files for Python's storage and tasks; the summary models |
| Switches of every production role, read from `deploy/runtime_env.yaml` and the charts (`production.py`) | |

A recording is `live` (words on the socket), `batch` (transcribed after it ends) or `upload`. Every step of the server
is its own process, so it can die at any write.

**What breaks** (`trouble` is the chance per step): a worker dies before or after any write; a store refuses a write, or
makes it and loses the answer; the audio store is down for a whole step; a Go commit fails until it is tried again; a
message comes twice or late. **What a person or phone does** (`extras`): delete at any moment, turn cloud sync off,
name a speaker, move between Go and Python, bring a missing part after the card is finished (`late`), bring the whole
recording again (`copy`), record with a dead socket (`offline`), a card near the 1 MiB limit (`big`), a file the
recognizer always fails on (`bad`), a file nobody can read (`garbage`).

**What is checked** (`outcomes.py`), after the trouble stops, and again after every message came once more and the
temporary audio expired:

- every second is text on a card, or has a reason: too short for Home, refused and still on the phone, deleted;
- nothing is said twice, and nothing deleted comes back;
- every line has a speaker, and two voices are never one speaker;
- every second a card says can be played, unless the person turned storage off;
- one bad recording never stops the others;
- no step fails on its own.

`cases.py` holds the journeys that always run first. Each names the fix it failed without. One with `open` shows a bug
nobody has fixed: the run fails when the bug stops showing, or when anything else breaks. The rest of the time goes to
random seeds. A broken journey prints its seed; `--state-dir` keeps `lane-*/stories/` (what happened, step by step) and
`lane-*/broken/<seed>/` (logs, documents, queues). A seed fixes the plan and the faults, not the thread timing inside
a step, so run a broken seed a few times with `--plan`.

The short run skips random plans that may meet an open bug (`Journey.may_meet_an_open_bug`), so what it reports is new.
The night (`--everything`) skips nothing: compare its broken journeys with the `open` cases first.

## Scenarios

The existing listen/pusher gauntlet runs these scenarios after its existing
emulator-concurrency tail. The standalone wrapper runs only these scenarios.
Both use the same emulator-owning shell. No CI workflow or budget change is
required. The runner prints `added_wall_seconds` including scenario and child setup.
An explicit `--state-dir` is retained even without `--keep`; only a freshly
created automatic temporary root is eligible for automatic cleanup.
Relative roots are resolved before child launch. In the combined gauntlet,
`--state-dir` retains lifecycle diagnostics under its `lifecycle-sim/` child;
only the parent runner receives unrelated CLI options.

For helper unit tests, `BACKEND_UNIT_TEST_FILE_LIST` must name a text file
whose single line is `tests/unit/test_lifecycle_sim_unit.py` (relative to
`backend/`), then run `bash backend/test.sh` from the repository root. It is a
list-file input, not a test path or comma-separated list.

The preflight rejects reachable ADC, explicit service-account credentials,
ambient Cloud SDK configuration, real project IDs, and remote emulator
endpoints before constructing the stack. Collection and execution run under
`block_outbound_network`; child environments use the stack's allowlist and
private home/config directories.

`LifecycleSim` is the shared WP-B fixture. It exposes `seed`, `seal`,
`register`, `age`, `sweep`, `recover_nojob`, `drain`, `tick`, `row`, `job`,
and the derived `phase`. Each scenario owns one synthetic capture. Admission,
privacy checks, artifact staging, scheduler leases, ordered merge and
projection are real. `FakeSTT` and `PipelineWorker` replace GPU model leaves;
the summary control uses the existing stack's provider leaves with the real
recovery processing coordinator. This measures lifecycle behavior, not model
quality or live deployment health.

`finalize_before_results` drives real durable admission, lease, finalizer and
completion transactions for a server-batch capture before its worker runs.
Two ordering invariants cover finalization before committed results (including
whether result arrival re-arms a generation) and completion with an open
upload session. The captures and tokens are synthetic; incident owner rows
are never replayed here.

The simulator's local storage subclass adds the artifact stream-upload method
to the existing stack adapter while preserving its create-only and generation
preconditions. Production storage implementations are unchanged.

Pass `stt_profile=STTProfile(exhaustion=(ExhaustionWindow(...),))` to script
vendor errors/empty results/zero capacity on the shared `VirtualClock`.

`age_job_row(DocumentReference, seconds)` shifts existing batch/finalization
job clock fields without changing source audio clocks. `BoundaryFault` fails
one exact seal/register/admit operation once. The instrumented listener also
accepts those boundary names in the existing
`OMI_STACK_RECORDING_LIFECYCLE_FAULT` selector's `phase` field. Boundary
selectors contain exactly `uid`, `conversation_id` and `phase`: these
operations have conversation scope, so a `recording_session_id` is rejected
rather than ignored. Recording-session lifecycle phases retain their existing
four-field selector. A fired boundary writes one `write_failed` event with
`scope=conversation` to `recording_lifecycle_fault.jsonl`. Production
entrypoints never import the installer.

Known leaks use `xfail(strict=True, raises=LifecycleInvariantError)`: only a
final invariant assertion can satisfy the expected failure. Fixture setup,
transport, proof and worker failures remain red. To verify the actual failing
assertions locally, run `run.sh --keep --runxfail`; that option disables pytest
xfail handling and is never part of the CI runner chain.

The two-replica admission case is an ordinary green regression after #24587.
It first reproduced duplicate entry on the earlier main, then tripped its
strict XPASS on the merged fix before that obsolete marker was removed.

Lead ruling `1c8084` (2026-11-04) requires unreproduced leaks to remain green
or explicitly skipped, rather than manufacturing an expected failure.
