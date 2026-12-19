# Pipeline lab

## Start here

Run from `backend/`. Three commands cover most work:

```bash
python -m testing.pipeline_lab affected                       # which scenarios and stages your diff can change
python -m testing.pipeline_lab scenario run [NAME ...] --keep DIR   # run them (default: every committed scenario)
python -m testing.pipeline_lab view DIR                        # look at the result in a browser (loopback)
```

- **A pass** means every `expect` row of the scenario held on the conversations the real v3 code built, and
  on the answer the product's Home route gave (exit 0). `failed` (exit 1) is a check that did not hold, or
  `nondeterministic` when `--repeat` runs disagree; `error` (exit 2) is a run that could not finish.
- **The run directory** goes to `--keep DIR`, else a fresh directory under the scenario lab root's
  `scenario-runs/` (printed at the end); never into git or the system temp directory. Both are owner-only: a
  new `--keep` directory is created `0700`, and an existing one that is group/other accessible is refused.
  `view` takes it, a `scenario compare` directory, the lab store root, or one day-replay run, and opens
  the matching page. `python -m testing.pipeline_lab scenario summary DIR` prints the verdict as markdown
  for a pull request.
- Agents: read [AGENTS.md](AGENTS.md) before judging a change with the lab.

For speaker labeling experiments (corpora, silver truth, arms over real days, production diagnosis), see
[speakers/README.md](speakers/README.md).

## What the lab is

Two tools share this package. **Scenarios** script one capture -> Finish -> Home story in a small JSON
file and run it through the real conversations v3 code on a local emulator in well under a minute.
**Day replays** replay one recorded day and cache every stage's output so people and agents can browse
the result next to what production produced that day. In a classic day replay, transcripts come from
STT cassettes when the overlay selects them (else the stored production transcripts), and conversation
boundaries and speakers are production's own, taken from the stored rows; the chain then runs the real
product code for discard, notes, memories, tasks, would-have-fired notifications, goals, the daily summary
and the chat index. A v3 day replay runs the real v3 builder, so its boundaries are the product's.
Engine code lives here. **Data and verdicts never do.**

## Privacy (hard rules)

The run store, corpus days, audio, snapshots, LLM call logs and verdicts hold
private data. They live outside Git under owner-only modes (dirs `0700`, files
`0600`), and the store refuses any root inside a git worktree. Never commit a
real uid, credential, name, conversation id, transcript, verdict, screenshot or a
path to private data. Tests use synthetic fixtures only. Replays run under the
synthetic uid `local-dev-user`.

## Layout

| Path | Role |
|---|---|
| `contracts.py` | The single source for the store contract: typed records, the ordered `Stage` enum, item kinds, marks, `content_key`, time helpers. Stdlib only. |
| `store.py` | Private roots, id validation, atomic JSON writes, locked JSONL appends, corpus/run/cache/verdict readers and writers. |
| `keys.py` | Stage cache key: stage, input hashes, `backend/` tree hash, overlay hash, model config. |
| `ledger.py` | File-backed USD ledger with a hard cap; LLM, embeddings and STT all reserve on it. |
| `worktrees.py` | Pinned detached worktree per ref, tree-hash lookup, `python -I` arm runner. |
| `llm_proxy/` | LLM record/replay proxy with cap and per-call log; `fake_upstream.py` is a scripted gateway for tests and the smoke. |
| `registry.py`, `orchestrator.py` | Stage-driver and tool registry; the ordered, cached stage walk. |
| `cli.py`, `__main__.py` | The command line. |
| `seed/` | Snapshot reader, start state, emulator seed writer, synthetic snapshot, `corpus.py` (`corpus add-day`). |
| `stack/` | Lab environment: config, network guard, virtual clock, overlay, `runtime_env.py` (production overlay), `chain_smoke.py` (local-stack smoke). |
| `vector/`, `sinks/` | In-process vector index and embedders; capture-only side-effect sinks (pushes, webhooks, telemetry). |
| `chain/` | Ordered conversation driver, export, `entry.py` (process entry for the chain stages), `fake.py` (hermetic stand-in engine), `plugin.py`. |
| `day/`, `baseline/` | Day-level outputs; production normalization, pairing and status (the one implementation). |
| `timeline/`, `cassette/`, `lanes/` | Day timeline and lanes; STT cassettes (vendor prerecorded and Parakeet batch adapters); record/batch and sync replay; `lanes/plugin.py`. |
| `inspector/` | Stdlib server and static UI; `sample_run.py` (synthetic Lumen Bay day). |
| `v3/` | Conversations v3 replay: `feed.py` (recordings, arrival instants), `tasks.py` (loopback Cloud Tasks and its queue model: slots, retries, filler, missing queues), `driver.py` (event loop), `product.py` + `run.py` + `entry.py` (real v3 code), `export.py` (contract rows, pairing by recording), `corpus.py` (add-day ingest), `select.py` (pipeline choice), `fake.py`, `smoke.py`, `prod_export.py` (read-only v3 exporter), `compare_metrics.py` (metric `stages`). |
| `scenario/` | Scripted capture -> Finish -> Home stories (see [Scenarios](#scenarios)): `spec.py` (file format, event plan), `checks.py` (expectations, outcomes), `ops.py` (events as product calls), `run.py` (one scenario in process), `budget.py` (operation counts, no-op writes, budgets), `home.py` (the Home routes, paging), `stack.py` (command, emulator bring-up, report), `compare.py` (arms against a baseline), `metrics.py` (per-arm metric extractors), `scenarios/` (committed synthetic scenarios), `IMPORTER.md` (slice 2 design). |
| `ideal/` | Ideal days: `packet.py` (numbered lines), `schema.py` (validator), `score.py` (structure scoring), `runs.py` (score table and per-card diff across runs, no text), drafting passes. |
| `speakers/` | Speaker identity: `peer.py` (loopback stand-in for the hosted diarizer, speaker cassettes), `scenario.py` (speakers in scenarios: peer, gallery, staged units, scorecard), `score.py` (scorecards on truth), `corpus.py` + `fixtures/` (committed public corpus, cassettes), `bench.py`, `silver.py`, `owner_export.py`, `compare_metrics.py` (metric `speakers`). |
| `sample.py` | Minimal synthetic run, used only when the inspector plugin is absent. |
| `quality_eval.py` | Golden quality evals in one entrypoint, numbers-only receipts: `ci` ($0, seconds: public-libri speaker floors, `evals/memory_accuracy` gold self-check, `evals/stt_wer` scorer self-check) and `ab --suite memory\|wer` (budgeted Luna vs Vertex PT memory A/B; Soniox vs Parakeet WER on public audio). |

## Store

Run store at `$OMI_PIPELINE_LAB_ROOT` (default `/Volumes/Ephemeral/pipeline-lab`).
Verdicts are a record, so they live apart at `$OMI_PIPELINE_LAB_VERDICTS`
(default `~/.local/share/pipeline-lab/verdicts`).

```
corpus/<day_id>/day.json                          CorpusDay (date, timezone, snapshot label, coverage)
corpus/<day_id>/timeline.json                     islands, unknown gaps, lane per conversation, evaluability
corpus/<day_id>/baseline/conversations.jsonl      production conversations, ConversationRecord shape (id = production id)
corpus/<day_id>/baseline/raw_conversations.jsonl  the same rows in snapshot shape, lab uid; the chain replays these
corpus/<day_id>/baseline/memories.jsonl           production rows of the day (carry conversation_id)
corpus/<day_id>/baseline/action_items.jsonl
corpus/<day_id>/baseline/daily_summary.json       {title, overview, highlights}
corpus/<day_id>/start_state/                      meta.json + <entity>.jsonl: the account before the day (approximate)
corpus/<day_id>/audio/index.json                  [AudioIndexEntry]; path relative to audio/, start = UTC instant of byte 0
cache/<stage>/<kk>/<key>.json                     stage outputs; cache/llm, cache/stt_cassette, cache/embeddings
stt_records/<record_id>/                          record-stt ledger.json, vendor_log.jsonl, record.json
runs/<run_id>/run.json                            RunRecord (ref, commit, backend_tree, overlay, stages, extra.stt)
runs/<run_id>/conversations/<id>.json             ConversationRecord (+ replay block)
runs/<run_id>/day.json                            RunDay: daily_summary, goals, memory_delta, notifications, chat_index, recap
runs/<run_id>/baseline.json                       version 2: pairs, groups, field classes, digest (baseline/compare.py)
runs/<run_id>/baseline/conversations/<id>.json    production twin in the replay's shape
runs/<run_id>/chain.json, chain_entry.json        per-conversation chain status; the chain process summary
runs/<run_id>/ingest/<id>.json, index.json        replayed transcripts (transcribe stage)
runs/<run_id>/notifications.jsonl                 would-have-fired pushes (raw)
runs/<run_id>/sinks_egress.jsonl, sinks_telemetry.jsonl
runs/<run_id>/llm_calls.jsonl                     LlmCall (written by the proxy)
runs/<run_id>/vendor_log.jsonl                    what audio went to which vendor (+ outcome)
runs/<run_id>/decisions.jsonl                     serving pins, unpinned decisions, network refusals
runs/<run_id>/ledger.json, errors.log, chain_errors.log, processing_errors.log, <stage>.process.log
$VERDICTS/verdicts.jsonl                          Verdict, append-only; newest row per item wins; mark good|bad|clear
corpus/<day_id>/v3/recordings.jsonl               v3 days: the day's recordings (raw, lab uid); the v3 replay feeds these
corpus/<day_id>/v3/derived.jsonl, v3/meta.json    production's v3 conversations (raw) and day facts (live since, backfill runs)
corpus/<day_id>/baseline/v3_conversations.jsonl   production's v3 conversations in the contract shape: the v3 comparison target
runs/<run_id>/v3_driver.json, v3_tasks.jsonl      arrival plan and every event; every named task (enqueue, dedupe, due)
runs/<run_id>/v3_recordings.json                  where each replayed recording's speech went
```

A v3 conversation row adds `recordings` (source recording ids) and `v3` (`visible` on the phone's Home,
`home_hidden_reason`, `kind`, `tile_state`, notes state); its `structured` may carry `sections`,
`participants` and `gist`. Its id is derived from the uid, so pairing with production is by shared
recording (`baseline_id`, `baseline_ids`), never by id.

## Conversations v3

`run` replays a day through conversations v3 when the overlay turns `CONVERSATIONS_V3` on (the production
runtime env does) and the corpus day has v3 recordings; `model_config.pipeline: "classic" | "v3"` overrides.
Each recording is fed at its production arrival instant (`terminal_family_at`, else `record_sealed_at` + 60 s,
else `finished_at` + 60 s; stamps over 30 min late are ignored) as a fresh capture end through the product's
admission and durable finalization (`recording_short_path` wakes v3). Named Cloud Tasks run in process at
their virtual time (`service.reconcile`: outline, plan, commit, notes drain, created fanout) and the `*/5`
sweep runs while anything is pending. The lab writes the two app-capability markers the phone would
(`client_gate.note_client_seen`, `client_capability.note_capable`) so admission at stage `beta` is the
product's own decision, and removes them after the run. `model_config.v3` tunes it:
`{"arrival": "production"|"finish", "arrival_lag_seconds": 60, "tail_hours": 2, "sweeps": true}`.

Not replayed: on-open (foreground) notes and Retry, which need a user opening the app; listen's live
in-progress passes (the batch lane has no transcript until a recording seals); production's builder lease
state at the day start (`open_id`, outline cache).

Comparison: a replay conversation lists every production conversation that shares its recordings
(`baseline_ids`). A production row that pairs with no replay conversation but is listed there has status
`merged` (`merged_into` the replay id), not `missing`. The inspector shows pairing groups (`baseline/compare.py`
`strong_links`): a merge, split or regroup renders as one row group.

**Seeding.** The start state is written once per run before the first arrival. Conversations are
history, so each row is encoded with the product's harness seam (`encode_conversation_for_write`, the
stored shape) and written in batches of 200, not through the per-row processing upsert. Memories go
through the product's ledger commit, 200 per chunk, halved until a chunk fits Firestore's 1 MiB entity
limit. A focused goal is created in the background, then focused with `focus_goal`. A row that still
cannot be written is counted per kind and reason in the run warnings, never dropped silently; a blob
still sealed under the production key (`open_loop_extractions`) is cleared and counted (the product reads
an undecodable one as absent). The reset is a `recursive_delete` of the lab user. `chain_entry.json`
and the discard stage report phase timings (`environment`, `seed`, `seed_vectors`, `driver`, `export`,
`day`) and the seed's own per-kind timings.

**Typesense.** If the local Typesense is not listening, the run sets the product's kill switch
`TYPESENSE_CONVERSATION_INDEX_WRITES=off` (and a 1 s client timeout), records decision
`typesense_unavailable` and a run warning; otherwise every conversation write waits out the search
client's retries.

Segment `start`/`end` are seconds from the conversation's `started_at`. A verdict's
`conversation_id` is the production id when the item's conversation has one (the replay
id is kept as `replay_conversation_id`), so marks follow an item across runs.

Every record keeps unknown keys in `extra` and writes them back, so a field one
lane adds survives another lane's round trip. Item `key`s come from
`contracts.content_key(kind, content)`: a hash of normalized text (NFKC,
casefold, collapsed whitespace, edge punctuation trimmed), so a verdict on a task
or memory still matches after a re-run that produces the same text.

### Quality and sequence comparisons

```bash
python -m testing.pipeline_lab run --day "$DAY" --ref "$REF" --run-id trial-1 --llm-mode replay --no-cache
python -m testing.pipeline_lab quality-report "$OMI_PIPELINE_LAB_ROOT"/runs/{baseline,trial-1}
python -m testing.pipeline_lab quality-report RUN_ARM_0 RUN_ARM_1 --ground-truth PRIVATE_LEDGER.jsonl --json
python -m testing.pipeline_lab day-sequence DAY1 DAY2 --ref ARM_SHA --overlay PRIVATE_OVERLAY.json \
    --llm-mode replay --out PRIVATE_OUTPUT_DIR/sequence.json
```

`quality-report` prints only fixed metric keys, run ordinals, and numbers. Scenario arms can
also use `scenario compare --metric quality`. Scenario metric keys use each scenario's ordinal in
the verdict. Scenarios use the fake gateway's token estimates and, when configured, the queue
model's per-call latency. Day replays use upstream timing recorded in each LLM cassette. Old
cassettes remain readable and contribute to call counts, but may have no timing samples.
Use `run --no-cache` with a warm LLM cassette for live execution without new upstream calls.

### Hill-climb experiments

```bash
python -m testing.pipeline_lab experiment run --plan PRIVATE_PLAN.json --days D1,D2 --name exp1 \
    --budget-usd 0.30 --llm-upstream URL --token-file PRIVATE_TOKEN
python -m testing.pipeline_lab experiment compare --name exp1 --arms S1,S2,bc --baseline S1 --noise-arm S2 \
    --days D1,D2 [--root-for S2=OTHER_ROOT] [--ground-truth PRIVATE_INTERVALS.jsonl] [--json]
```

`PRIVATE_PLAN.json` maps each arm to `{"worktree", "env", "v3", "overlay"}`. `run` replays every (arm, day)
one at a time in the standard replay mode as `<day>-<arm>` (labels lowercased, `_` to `-`, one emulator project
per run). A run with any non-200 LLM call is rerun once on the same proxy cache (`-r1`); if it still fails, the
experiment stops. `compare` refuses runs with non-200 calls and prints day totals per arm, deltas against the
baseline, and `**` where a delta exceeds the `|noise arm − baseline|` floor. Besides the core keys it scores
`dup_adjacent_title`, `title_lang_mismatch`, `title_lag`, `recording_topic_burial`, per-lane
`all_lane_cost_*` (uniform rates, cache hits priced), `non_200_calls`, and with `--ground-truth` (`{"start",
"end"}` rows; labels are never read) `hidden_real_min`. Output is numbers, arm labels and days only.
The fragmentation rate divides all non-discarded cards by the union of their speech intervals in hours,
summed across days before division. A recording counts as buried at most once. It needs ten minutes
inside a locked non-passive card, less than half the card's span, and at least 50 in-card words with no
topic overlap with the title. The scorecard also shows task, duplicate, loop and junk counts. Daily recall
reports distinct linked episodes per day and separately counts duration bullets in the overview when
highlight slots fill. These are coverage proxies. They do not judge the quality of the generated text.

Simulated v3 day runs generate repeatable action-item document IDs per day and creation order.
Explicit IDs stay intact. This keeps a newly created task from changing later notes cache keys.
Replay mode records zero incremental upstream spend, while recorded latencies and token counts
remain available.

Both classic and v3 day runs write numeric metrics to `quality.json`. Give each replay an unused
`--run-id` to name its directory. The inspector day page shows the counts under **Replay quality**.
Zero-owner and second-person counts cover shown cards. The second-person rate uses shown zero-owner
cards as its denominator. Echoes count adjacent turns from different speakers starting within two
seconds of each other with at least three tokens each and 75% token overlap against the shorter set.
Task and memory duplicates count unordered pairs across all exported day cards, including hidden cards,
at 75% token Jaccard similarity (minimum two tokens per task or three per memory). Non-Latin task
counts use the day or user language (`en` or unset). Third-party memory counts require an explicit
attribution on the stored item. Older exports may lack that field. Title counts include generic and
fragment placeholders. All are heuristics for comparing arms on the same input day.

Card duration thresholds include hidden cards. Pairwise overlap covers shown cards, counting
each overlapping pair. Leakage counts hidden cards with each kind of derived effect, hidden
cards referenced by the recap, and shown cards whose effective kind or Home hidden reason is media or
background. `uncertain_background_promoted_shown` counts shown cards whose passive outline the
planner promoted to a non-passive kind. Legacy recaps without
references use observed generator inputs. A card can trigger
more than one leakage check. The recap coverage counter distinguishes a generation call from a
declined recap or an existing summary. Notes latency sums each shown card's timed outline,
title and notes calls through the notes stage. It excludes queue waits, STT and unrelated work.
Title TTFT comes from the first explicit title call or the outline when it supplies the title.
Percentiles use nearest rank. Sample counts distinguish missing timings from measured zero.
Firestore counts cover the driver and recap phases.

The optional private ledger uses the corpus local date and timezone. Windows accept start/end
pairs, `{"start": ..., "end": ...}`, or local time ranges such as `09:15–09:30`. Device filters
support Omi, desktop and phone aliases. Attribution windows count cards carrying owner words.
Timestamp windows flag missing or reversed bounds and bounds outside the local day. Unrecognized
kinds and device labels count as unscored. Only window counts, flag counts and pass rates are
emitted. Keep the ledger and run files under the private lab root.

Set `model_config.v3.stt_cassette: true` to use the current run's cassette projections from
`ingest/`. An existing `model_config.stt` selection also enables those projections. An absolute path
names a private run-shaped bundle containing `ingest/<recording-id>.json` transcript
projections, for snapshots where the classic ingest lane lacks the v3 recording's audio.
Unmatched recordings keep their stored transcript, and an explicit override matching no
recording fails. Omit both settings for stored-only v3 replays.

`day-sequence` takes consecutive dates in one timezone, runs one pinned ref and overlay, and
leases one local emulator project and Redis database for the sequence. The first corpus start
state seeds the account. Later days use the preceding day's Firestore state, rebuild the local
vector index from it, and seed that day's captured legacy desktop rows. Desktop rows preserve
their existing effects and Home visibility. Each day retains the normal v3 replay horizon and
runs its recap once. The summary counts newly added memories that repeat content added on an
earlier replay day, and cards that hold a current-day recording but extend outside the day's
bounds. Record mode uses one spend cap across the sequence. Live or private-data comparisons
should keep the individual run artifacts private.

## Scenarios

A scenario reproduces one capture -> Finish -> Home incident from a small JSON file, through the real v3
code. No deploy, no production data: the text is synthetic and the run uses the lab uid on a local emulator.

```bash
cd backend
python -m testing.pipeline_lab scenario check finish_after_reconnect_late_transcript   # validate, print the plan
<workspace>/bin/omi-heavy run -- python -m testing.pipeline_lab scenario run [NAME|FILE ...] \
    [--keep DIR] [--jobs N] [--repeat N] [--stt replay|record-local|record-vendor] [--windows vad|fixed] \
    [--speakers replay|record-local] [--json]
```

`run` with no names runs every committed scenario (`scenario/scenarios/*.json`). It needs `firebase`,
Java 21 (a Homebrew `openjdk@21` is used when present) and `redis-server`, runs each scenario in a fresh
process, prints a timeline, the resulting conversations and each check. Exit: 0 when every scenario passed
or failed as expected, 1 on a failure, an unexpected pass or a repeat that differs, 2 on an error.

**Format.** Documented at the top of `scenario/spec.py`: origins, batch-lane recordings (audio span,
recording session, seal, batch transcript landing, scripted lines with speaker and `is_user`), stream gaps,
device-sync fragments with arrival instants, a Finish tap (fast finish on or off, provisional latency, more
taps of the same button with `again_at`), real voices and an enrolled gallery (`speakers`), the account (`account`: cloud audio off takes the live lane;
`sync_off_at` turns sync off mid-run), Home history before the run (`seed`: visible, hidden-below-the-word-
floor, media, raw recording and discarded rows, in runs), an `env` overlay on top of this checkout's
production `backend-sync` profile, an operation `budget`, and `expect` rows. A row targets
`conversation_of` a label or `@finish` (`recordings`, `recordings_include`, `visible`, `on_home`,
`manual_end`, `hidden_reason`, `min_words`, `max_words`, `lines` (transcript lines with text: a repeated capture shows as extra lines), `kind`, `titled`, `has_notes`, `home_titled`, `home_has_notes`,
`holders`, `summary_owed`, `memory_runs`, `memory_final`, `speakers`: see [Speakers in scenarios](#speakers-in-scenarios)), `no_hidden_with`, `recording` (its `fast_finish` outcome), `finish_response` (what tap N
answered: `outcome`, `titled`, `has_notes`, `discarded`, `recordings`), `queue` (a Cloud Tasks queue's
loopback counts: `created`, `ran`, `retries`, `refused`, `dropped`) or `home_paging` (`visible_once`:
Home paged to its end shows every visible conversation once). Each row is optionally checked at an instant
(`at`; its verdict evidence is what that instant saw: `result.json` `checkpoints` keep each one's facts) and
named (`label`). Use `holders: 0` to check that no conversation owns the recording at that instant.
Use an empty `speech` list to script audio that resolves without words.
`expected_failure: {"reason", "checks": [labels], "strict": true}` marks a known bug; the fix PR deletes it.

**Queues, switches and failures.** By default a loopback queue has no limit, a task takes no time and a failed
task is not delivered again. A scenario's `queues` block turns on the queue model (`v3/tasks.py`): `limits` gives
a queue `slots` (tasks run at once), `min_backoff` / `max_backoff` and `max_attempts`; `missing` names queues
that do not exist (creating a task there fails as Cloud Tasks' `NotFound`); `cost` is how long a task holds its
slot (`task` seconds plus `llm_call` seconds per request it made to the fake gateway); `filler` puts synthetic
tasks into a queue that only hold a slot, standing in for other owners' work, so a backlog can be scripted. With
the model on, a task whose handler failed or answered "retry" is delivered again after the queue's backoff
(timeline outcome `retry`), and one that runs out of deliveries is an error. A task's writes land when it starts
(the lab clock does not move inside one event): the model reproduces waiting for a slot, not a slow task's
partial state. `switches` changes the product's environment at an instant (`[{"at", "env"}]`), which is how a
scenario flips a rollout switch with work in flight. `llm.fail` scripts gateway failures (the next `times`
requests whose model name contains `model` get `status`); `faults.memory_extraction: N` makes the first N runs
of the product's memory extraction raise (a labelled stand-in: the product absorbs a failed model call there).
Tasks of a split builder stage (a reconcile payload with `stage` or `lane`, and `POST
/v1/conversations-v3/memory`) run through the product's own route handlers, so their dispatch and retry answers
are the product's. `result.json` carries `queues` (the counts per queue) and `llm_models` (requests per model
name). The committed `stage_queues_*` scenarios use all of this for the builder queue split
(`utils/conversations/v3/handoff.py`); `scenario compare --arms scenario/fixtures/arms/stage_queues.json` runs
any scenario with that switch on against off and reports metric `stages` (conversations, a digest of every
title and overview, memory runs, stage tasks).

**Operation counts and budgets** (`scenario/budget.py`). Every run counts, from the first event to the end:
Firestore document reads (a query's `offset`-skipped documents included: `RunQueryResponse.skipped_results`
counts against the queried collection, as Firestore bills them), writes, deletes and no-op writes (a write that left the document unchanged:
Firestore answers it with the document's previous `update_time`), by top-level collection and by collection
path, and vendor calls (requests to the fake LLM gateway; fast-finish STT calls and cassette plays). The
counts are taken at the emulator client's GAPIC API, the client `database._client` hands the product, so
every SDK path is seen once; reads are counted as Firestore bills them. Each no-op write names its call
site. The lab's own reads (snapshots, flags, the driver's pending check) are shown under `by_scope.lab` and
never budgeted; Home route calls count under `home`. Reads through a real-time TTL cache (`dream_control`, a ten-second `time.monotonic` cache) depend on
host speed, so they are kept apart in `wall_clock_reads`: shown, never totalled, budgeted or compared. So are the account-document reads and writes of the detached AI
profile refresh (`utils/ai_profile_refresh.py`, `racy_ops`): its write is fenced against concurrent effects on
its source conversation, and whether it lands depends on thread timing inside one event. A scenario run does not leave that refresh detached: it runs where
the product schedules it, on the calling thread (`scenario/run.py` `run_profile_refresh_at_trigger`), because the
race also moved counted results: the conversation and tombstone reads of the refresh and, through the profile text
in the outline context, the number of outline calls. Those are what the fixed order makes repeatable. The refresh's
account-document reads and writes stay in `racy_ops` all the same: still shown, still left out of totals, budgets
and the comparison between repeats. To find where a count comes from, run with `OMI_PIPELINE_LAB_WRITE_SITES=1`: `ops.write_sites` then names the
call site of every write (it walks the stack on each commit, so it is off by default). The counts are in `result.json` and the verdict row
(`ops`), a column of `scenario summary`, a line of the text report and a table under the verdict in the web
view, and they are compared between `--repeat` runs like every other result field. A scenario's `budget`
(`{"reads": N, "writes": N, "deletes": N, "noop_writes": N, "vendor_calls": {"stt": N, "llm": N}, "note"}`)
turns each key into a check labelled `budget_<key>` (`budget_vendor_stt`) that fails above the cap. Set a
committed scenario's budget from its measured counts plus a small margin; when it shows no-op writes, set
`noop_writes` to the current count and say where they come from in `note`, never higher to hide them. A change
that moves a scenario past its budget fails it: raise a budget only with the reason in the pull request; a new
no-op write site is a finding to report, not a cap to raise.
Read no-op sites against the lab clock: it does not move inside one event, so a write of a `now`-derived
value (a v3 lease renewal's `until`, `database/conversations_v3_leases.py` `renew`) repeats exactly in the
lab where production's would move.
The two tie rules (a tap at a seal's instant runs first; two recordings starting together are refused) are
explained there too. Events run at their scripted instants (`--clock tick` adds real elapsed time).

**Audio.** A recording or sync fragment may give `audio_file` (a PCM WAV, relative to the scenario file)
instead of `speech`. Its words come from an STT cassette for that exact audio, then pass through the lane
code a day replay runs: production's decode, the real `PipelineWorker` (windows, packing, validation) and
`projection_segments` for batch recordings; `retrieve_vad_segments` and `postprocess_words` for sync. VAD is
the local Silero model; speaker labels come from the cassette and speaker identification does not run, unless
the scenario has a `speakers` block ([Speakers in scenarios](#speakers-in-scenarios)).
`--stt` picks how words are found:

- `replay` (default): committed `synthetic` cassettes (`scenario/fixtures/stt_cassette/`) and the lab
  root's cache; a miss is an error naming the command that would record it. No network.
- `record-local`: local Parakeet (production's `parakeet-tdt-0.6b-v3` checkpoint on CPU, the product's
  decoding). An optional extra in its own venv (`requirements-local-stt.txt`), never imported by the default
  lab. It transcribes **VAD-packed speech spans** by default (production's local Silero VAD, spans padded 0.2 s,
  joined across pauses up to 0.3 s, packed into windows of at most 30 s, the way the batch worker cuts speech);
  `--windows fixed` cuts plain 30 s windows instead. Fixed windows that mix speech with exact digital silence
  make the CPU model return no words for the whole window: measured 2026-11-26 on a two-voice LibriSpeech mix,
  38 of 102 words in fixed 30 s windows, 102 of 102 with VAD spans. The recorder never adds noise to the audio.
  The windowing is part of the local cassette's model key (`.../cpu-fp32/vad`; fixed windows keep the original
  key) and is recorded in the cassette's `source_detail` (mode, VAD model and parameters). Measured word error
  rate on synthetic speech: 2.3% on 60 s, 7.2% on 10 min (fixed windows). Local cassettes are evidence for the
  stages after the words (VAD windows, projection, landing, Finish, planner, speakers, Home), never for
  transcription quality. `record-stt --adapter local [--windows fixed]` records a day the same way.
- `record-vendor`: the vendor prerecorded adapter with a spend cap (`--stt-budget-usd`); needs credentials
  and an `stt` provider and model pin in the scenario.

Without an `stt` pin the run takes the best cassette recorded for the file: vendor, then local, then synthetic.
Committed STT cassettes are `synthetic` (`scenario/fixtures/stt_cassette/`), or `local` cassettes of committed
public speaker-corpus audio (`speakers/fixtures/stt_cassette/`; the loader refuses a local cassette whose audio
hash is not a committed public corpus file). To commit one, record it with `--stt record-local` and copy it from
`$OMI_PIPELINE_LAB_ROOT/cache/stt_cassette/<kk>/` into that directory.

**What runs as product code.** Each run lists its stand-ins in words, from its own counters, in
`result.json` (`stand_in_notes`, `audio_steps`), `verdict.json`, the text report and the web view. In short:

| Step | Product code | Stand-in |
|---|---|---|
| Capture admission, recording rows | `triggers.mark_new`, `upsert_conversation_with_lifecycle` | none |
| Finish tap | `retrieve_in_progress_conversation` picks the branch; with nothing in progress, `finish.finish_live_window` | Capture in progress: the finalization job's capture close is written as its outcome at the seal; the job does not run. |
| Record admission, fast finish | `batch_pipeline.live._manual_finish_admitted` -> `promote_manual_end` -> `fast_finish.run` | `admit_recording` does not run; one unit over the whole recording (one retained reference, read as silence), a privacy check that allows, funding open. STT returns the recording's lines: scripted, or the cassette words of an audio recording; per chunk (`_transcribe_words`, the lines inside the chunk's window, no language probe) on the chunked path that ships, per unit (`_transcribe`) on the kill-switch path. |
| Batch transcript landing | `update_conversation_segments`, `triggers.committed_sync_assignment` | The landing stamps `record_projection_revision` and the sibling completion's seal proof (`record_units_landed_seal_at`). The projection transaction (`replace_record`, its manual-end promotion, receipts) does not run, nor does the native completion that writes the sync-content ledger and consumes a recording-scoped Finish intent. So a Finish after a batch transcript landed is answered `requested` in the lab (`_native_projection_state` reads no ledger: `pending`) where production cuts, and a recording-scoped intent (#26288 fallback) is never consumed: scenarios do not judge `manual_end` in those two shapes. |
| Account settings | `users.set_user_private_cloud_sync_enabled` (start, `sync_off_at`) | The fast-finish privacy check reads that setting through `users.get_user_private_cloud_sync_enabled` instead of the batch privacy fence's generation read; the in-transaction fence of the write is the product's. |
| Device-sync fragment | `mark_new`, `upsert_conversation_with_lifecycle`, `committed_sync_assignment` | `/v2/sync-local-files` intake and its job do not run, so a fragment is its own recording unless it gives `appends_to` (a scripted fragment of the same origin that arrives strictly earlier and appends to nothing itself): then its lines land on that fragment's recording after every file appended before it, as sync appends the next file of a talk, the recording's end never moves back, and checks name the fragment that made the recording (production can also append it to the live recording it overlaps; that shape is covered by `tests/unit/test_sync_live_repeat_lines.py`). Its lines carry the `sync:` speaker scope the sync pipeline stamps. |
| Reconcile, planner, notes, Home | `service.reconcile`, `service.sweep`, loopback named Cloud Tasks, the Home routes | Every LLM answer is the lab's fake gateway: one conversation per stretch, a new one at a line containing `switching topics`. |
| Split builder stages | the task routes themselves (`routers/conversations_v3_tasks.py` `reconcile` with `stage` / `lane`, `extract_memory`), so `service.run_summary_task`, the user-lane pass and `memory.extract` run as the queue would call them | Cloud Tasks is the loopback queue; with a `queues` block its slots, backoff and missing queues are the scenario's numbers, not production's, and filler tasks stand in for other owners' work. The OIDC check of the routes does not run. |
| Batch per-unit language (`lanes/custody.py`) | `batch_language.resolve_language(input, unit_wav, surface='batch')`, intake's `_frozen_language_proof`, `audio.with_context` | The vendor LID answer comes from `LidCache` (per probe WAV sha, committed synthetic answers in `scenario/fixtures/lid/`); the self gate is pinned off (shadow only in production). A unit intake's guarded-unit route sends to the provider stage runs the real `ProviderSttStage.run` (Velma cassette keyed apart from recovery's; funding allows). `--language-source record` freezes the native record proof instead (`record_language.classify_wav`: every 30 s window through vendor LID and the self gate, any refusal freezes `und`; with `speech_first_lid` a window under 1 s of strict-VAD speech is skipped); the self gate is `SelfLidCache` (Whisper-base top-1 on this Mac, `p_supported` 1 for a Parakeet language, else 0), which passes more windows than a gate with a probability floor or an unavailable gate. |
| Batch custody: worker, quarantine, recovery (`lanes/custody.py`) | `batch_pipeline_intake.admit` into `SimStore` (real privacy fence), `Scheduler` + `Pump.run_once`, `PipelineWorker` with `StagedAudio`, `QuarantineRecovery.recover` (guard rules, strict VAD, `recovery_recognizers.transcribe`, second provider, silence closure), `pre_recorded.modulate_batch_words`, `projection_segments` | Worker VAD is local Silero (production: GPU pyannote); worker words and the padded retry are the unit's cassette words (production: Parakeet); diarization is the cassette's speaker labels; artifacts are in memory; Velma and Soniox answers are `VendorCassette` rows keyed by the sha256 of the exact request bytes (`scenario/fixtures/stt_vendor/`, else `$ROOT/stt_vendor/`; a miss names `--stt record-vendor --stt-budget-usd`; Soniox is replay only, and a miss stops that conversation). Each stage runs under its production service env (`backend-sync`, gke `parakeet`, `backend-integration`) plus `LAB_PINS`. Scenario JSON cannot express this path yet: it runs as `tests/unit/test_pipeline_lab_custody.py` and `python -m testing.pipeline_lab.lanes.custody --units DIR`. |

**Invented text.** `scenario/invented_text.py` (`classify`, `invented_report`) labels transcript text no one spoke:
subtitle credits ("Thank you for watching.", "Norsk teksting av ..."), scripts nobody in the recording speaks (kana on
an English day; pass `spoken_scripts=('cjk',)` for an English plus Chinese speaker) and function words of a language
nobody spoke. It counts invented segments and words and invented-only conversations by `words_provider` and stage,
numbers only. `test_pipeline_lab_custody.py` pins both arms with plain asserts: with `speech_first_lid` off a near-silent unit
reaches Velma through quarantine recovery (after an `unsupported_language` refusal, a native-record proof refusal or
an `empty_asr` failure) and invents text; with it on the unit closes below the speech floor with no vendor call.

### Speakers in scenarios

A scenario with a `speakers` block runs the product's speaker code on real voices (`speakers/scenario.py`):

```json
"speakers": {"peer": true, "gallery": {"user": "owner.wav", "person-a": "a.wav"}, "truth": "truth.json",
             "recording": "B", "receipts": "recording"}
```

- **Peer.** The run starts a speaker peer (`speakers/peer.py`, loopback) before the lab environment and sets the
  product's `HOSTED_DIARIZATION_API_URL` and `HOSTED_SPEAKER_EMBEDDING_API_URL` to it (after the overlay, so
  its port never changes the overlay digest); its port joins the network guard's loopback peers.
  `--speakers replay` (default, CI) answers from speaker cassettes only (a miss is HTTP 409); `--speakers
  record-local` runs production's diarizer code (pyannote community-1, WeSpeaker) on this CPU for a miss, from the
  local-models venv (`OMI_PIPELINE_LAB_LOCAL_SPEAKERS_PYTHON`, `HF_HOME`, `HF_HUB_OFFLINE=1`). Cassettes of
  audio that is all committed and public go to `speakers/fixtures/cassettes/` (commit them); any other audio
  records under the private lab root. CPU fp32 answers are an approximation of the GPU model's: evidence for
  what comes after the model (assignment, naming, thresholds, persistence).
- **Expect.** A `conversation_of` row's `speakers` field scores the conversation's persisted segments against
  the truth (`speakers/score.score_conversation`, segment clocks moved from the conversation's `started_at` onto
  the recording's audio clock): `attribution_min`, `owner_precision_min`, `owner_recall_min`,
  `named_accuracy_min`, `named_coverage_min`, `wrong_name_max`, `owner_words_max`, `voices` (`N` or
  `[N, tolerance]`), `final_pass` (the run's last `run_batch_final_pass` outcome) and `resolution` (the stored
  `speaker_resolution.status`: the app numbers voices only when it is `resolved`). A rate with nothing to measure is `null` and fails a minimum. The scorecard (numbers only)
  is on each conversation row in `result.json` and in the verdict's actual; `scenario compare` reports it as
  metric `speakers` (`speakers/compare_metrics.py`).

| Step | Product code | Stand-in |
|---|---|---|
| Batch-lane diarization | `utils.stt.diarization.HttpDiarizer` posts each unit's PCM to the peer (`/v2/diarization`: community-1 turns); the real `PipelineWorker` and `projection_segments` with the unit as batch scope, as the production projector calls it; the stored segments are the projection's own | the answer is a cassette (CPU fp32 when recorded locally) |
| Gallery | `extract_embedding_from_bytes` (peer `/v2/embedding`), `set_user_speaker_embedding`; people through `create_person`, `add_person_speech_sample`, `update_person_speech_samples_version(3)`, `set_person_speaker_embedding`; a paid plan through `update_user_subscription` when people are enrolled (naming people is a paid entitlement) | written before the first event, not counted |
| Resolver and final pass | `process_conversation` -> `resolve_speakers_for_processing` (`_resolve_original_batch`, `batch_identity_evidence.load`, `voice_centroids.extract`, embeddings through the peer, `resolve_conversation_speakers`, `apply_speaker_resolution`) and `run_batch_final_pass` (`HttpDiarizer` on the assembled audio, `run_final_pass`) | The batch pipeline store and its encrypted artifacts are never written: `load_reference`, `artifacts.load_result` and `artifacts.fetch_audio` are answered from this run's batch lane (the worker's payload and the unit WAV), and the store handle and runtime stage are replaced |

`receipts` says whom those stood-in receipts name. `recording` (default) is what `batch_pipeline/projection.py`
writes: the conversation the unit was projected into, the recording. The stand-in applies the product's own
ownership rule (`database/batch_final_pass.receipt_owners`): a conversations-v3 row owns receipts naming its
`v3_recording_ids`. **This is how the lab caught a production escape (2026-11-26):** on `origin/main` the resolver
and the final pass on a v3 conversation got `skipped_merged` (voices grouped, attribution 1.0, nobody named); with
the fix both speaker scenarios pass (`scenario compare origin/main --worktree --metric speakers`: final pass
`skipped_merged` -> `success`, owner recall 0 -> 1, named accuracy 0 -> 1). `processed` remains a labelled
what-if for experiments: the receipt names whichever conversation the pass runs on. For a real-data check of the
same path, see [the speaker lab](speakers/README.md) (`diagnose`). Record a speaker scenario's cassettes with
`scenario run NAME --stt record-local --speakers record-local` (a few minutes on CPU), then commit the new
files under `speakers/fixtures/`.

**Isolation, `--jobs`, `--repeat`.** Each scenario process (each repeat too) gets its own Firestore project
`demo-lab-<run id>` on one multi-project emulator, its own leased Redis database, its own blob root and
Typesense writes off, so `--jobs N` runs N at once on one stack. `--repeat N` runs each scenario N times and
compares the repeats with `determinism.compare_runs`; any difference makes it `nondeterministic`. Peers, in
order: `FIRESTORE_EMULATOR_HOST` + `OMI_PIPELINE_LAB_REDIS` when both are given; the host's shared stack
(`scenario stack up|down|status`, pid file under the lab root); else an emulator and `redis-server` started
for the run (with only `OMI_PIPELINE_LAB_REDIS` given, that Redis and a started emulator).

**Run directory.** `run.json` (ref, tree, jobs, repeat, isolation), `verdict.json` (outcome and per-check
expected and actual), and per scenario `scenario.json`, `result.json`, `home.json`, `v3_tasks.jsonl`,
`decisions.jsonl`, `repeat-<k>/`.

**`scenario compare`** runs the same scenarios on several *arms* and compares every arm with a baseline arm.
An arm is `{"name", "ref", "overlay", "env"}`: product code from `ref` (omitted or `null`: this working tree;
a ref runs in a pinned worktree with this checkout's lab vendored in), then on top of each scenario's own `env`
an optional lab overlay file (`{name, env, serving, gates, model_config}`, the [overlay schema](#command-line))
and then `env`, which wins. Arms may share a ref and differ only by overlay or env (a threshold sweep).

```bash
python -m testing.pipeline_lab scenario compare BASE [HEAD|--worktree]        # arms base (BASE) and head (HEAD or this tree)
python -m testing.pipeline_lab scenario compare --arms arms.json [--baseline NAME]
python -m testing.pipeline_lab scenario compare --arm off \
    --arm '{"name": "t8", "env": {"SOME_THRESHOLD": "8"}}' --arm '{"name": "t30", "env": {"SOME_THRESHOLD": "30"}}'
#   common: [--scenario NAME ...] [--metric NAME ...] [--keep DIR] [--jobs N] [--timeout S] [--clock frozen|tick] [--json]
```

`--arms FILE` holds `[arm, ...]` or `{"baseline": NAME, "arms": [...]}` (overlay paths relative to the file);
`--arm` takes an arm as JSON or `NAME[@REF]`. The baseline is `--baseline`, else the file's, else the first arm.
Output: `DIR/<arm>/` (a `scenario run` layout per arm: `base/` and `head/` in the two-ref form), `DIR/.arms/`
(each arm's effective overlay, 0600) and `compare.json` (schema 2):

```
{"schema": 2, "baseline": NAME,
 "arms": [{"name", "ref", "sha", "backend_tree", "dirty", "env" (secret-shaped values redacted),
           "overlay": null | {"file", "digest", "env_keys", "serving", "gates", "model_config"}}],
 "base", "head",                       # the baseline and the first other arm's identity (schema 1 fields)
 "differs", "errored", "seconds",
 "scenarios": [{"name", "outcomes": {arm: outcome}, "differs",
                "arms": {arm: {"outcome", "differs", "conversations": [{"key", "base", "head", "fields"}]}},
                "base", "head", "conversations"}],   # schema 1 fields: the baseline against the first other arm
 "metrics": {"extractors", "modules", "keys", "values": {arm: {key: value}},
             "deltas": {arm: {key: delta}}, "errors": {arm: {metric: error}}},
 "harness": {"path", "ran": {"source", "sha", "tree", "dirty"}, "refs_differ", "drift", "note",
             "arms": {arm: {"ref", "sha", "tree", "same_as_ran", "same_as_baseline",
                            "changed": {"scenarios"|"fixtures"|"code": [path, ...]}}}}}
```

A conversation differs when its recordings, visibility, hidden reason, words or manual end differ (final
state). Exit 0 when no arm differs from the baseline, 1 when an outcome or a conversation differs, 2 when an arm
errored, a metric extractor failed, or the arms could not be set up. `view DIR` shows a compare whose arms are
named `base` and `head`; for other names open one arm's directory (`view DIR/<arm>`).

**Harness drift.** Every arm runs *this checkout's* harness: its checks, budget counting, verdicts and
scenario files, vendored into each ref's worktree. `compare.json` `harness` (and a `WARNING` line) says, per
arm, whether that arm's own ref carries a different `backend/testing/pipeline_lab` than the one that ran, and
which files (`scenarios`: expect rows and budgets; `fixtures`; `code`). An assertion weakened on a branch then
judges both sides in a branch-against-main compare: read the warning before trusting "both green".

**Metrics** (`scenario/metrics.py`). A metric is an extractor `(run_dir: Path) -> {key: int | float | str}`
over one arm's directory (`run.json`, `verdict.json`, `<scenario>/result.json`). Compare runs every registered
extractor (or those named by `--metric`) on every arm and reports a per-arm table (`"<metric>.<key>"`) and each
non-baseline arm's delta (numbers: arm minus baseline; labels: `same`/`changed`; missing: `null`). Metrics are
reported, never judged (they do not change the exit code unless an extractor fails). Built in: `ops` (reads,
writes, deletes, no-op writes, vendor STT and LLM calls summed over the scenarios) and `outcomes` (scenarios per
outcome, checks passed). To add one, put a `compare_metrics.py` anywhere under `testing/pipeline_lab/` (compare
imports every such module; `$OMI_PIPELINE_LAB_METRICS` adds modules by name, comma separated):

```python
from pathlib import Path

from testing.pipeline_lab.scenario.metrics import register_metric, scenario_results


@register_metric('speakers', description='speaker attribution per scenario')
def speaker_metrics(run_dir: Path) -> dict[str, int | float | str]:
    return {f'{name}.labelled': len(result.get('speakers') or []) for name, result in scenario_results(run_dir)}
```

`register_metric(name, extractor=None, *, description='', replace=False)` (a decorator or a call; names have no
dots and are unique), `scenario_results(run_dir)` yields `(name, result.json)` per scenario, `verdict_rows(run_dir)`
the verdict rows. Values are numbers or labels of at most 80 characters, never run text (no transcript, title,
name, uid or id); a bool, a non-finite number or a longer string is an extractor error (exit 2).

**The web view** (`view DIR`, or `scenario view DIR`) is a stateless read-only page on loopback: the verdict
and checks, Home as the route returned it with a snapshot picker and a "Not on Home" group, a timeline of
recordings, seals, landings, sync arrivals, gaps, Finish and checkpoints, a detail drawer, the stand-ins, and
base/head for a compare. "On Home" means the server's Home routes returned the conversation
(`GET /v1/conversations` and `/v1/conversations/live`, as the app calls them for a v3 account); the phone's
own client-side filtering is not modelled.

**CI.** The advisory job "Pipeline Lab Scenarios" (`.github/workflows/backend-hermetic-e2e.yml`) runs every
committed scenario with `--jobs 4 --repeat 2 --stt replay` on merge-queue, nightly reusable, scheduled and
manual runs; it skips pull requests and main pushes because it is not part of the merge gate. PR #27100
separately removes the workflow-level main-push trigger. The job writes the summary to the job page and
uploads the run directory (artifact `pipeline-lab-scenarios`):
download it and run `view` on it. It fails closed: it skips the scenarios only when the hermetic scope job
succeeded and answered exactly "no backend change" (the job then says "not run", with a notice); a failed or
unknown scope runs the full suite with a warning; and a run passes only when `scenario summary DIR
--require-committed --repeat 2` finds every `scenario/scenarios/*.json` in the verdict, run twice, with its
checks evaluated (exit 1 otherwise), so a run that executed nothing cannot be green. Measured 2026-11-26 on the lab host with the job's arguments: the 15 committed scenarios ran in 83 s,
the two speaker scenarios 7 to 9 s each, replay only, no torch (an earlier measurement of the 13 before them:
about 130 s, on a busier host; the five before those: 35 s); `.github/ci-budget.yaml` budgets the job at a 5-minute p50.

**Committed scenarios** (`scenario/scenarios/`), each with a budget from its measured counts:

| Scenario | Covers | From |
|---|---|---|
| `finish_single_recording_fast`, `audio_single_recording_finish` | Finish while capturing, fast finish, scripted and audio words | SCA-4386 |
| `finish_after_reconnect_late_transcript`, `finish_after_long_reconnect_gap`, `finish_transcript_never_lands` | Finish after a reconnect; a predecessor transcript late or never | SCA-4385, #26304 |
| `finish_next_opens_before_close` | a pendant pause: the next recording opens before the current one closes, then Finish | SCA-4385 class |
| `finish_after_second_close` | A closes, B closes two minutes later, then Finish must finish B, not A's still-live window | #26288, SCA-4434 |
| `reconnect_successor_lands_late` | a reconnect mid-speech: the next recording's transcript lands 11 minutes later and joins the open conversation, with no notes before it lands | #26749 |
| `sync_files_after_newer_speech` | device sync uploads an older talk as two files. The newer card locks between arrivals, and the older talk stays off Home until its extended deadline | v3 device-sync split |
| `finish_on_visible_conversation` | Finish on a closed conversation already on Home: a 404, and Home keeps its title and notes | #26241, #26242 |
| `finish_double_tap` | two Finish taps: one conversation, one fast-finish STT call | #26208 |
| `finish_no_closed_recording` | Finish with nothing to finish does not cut the next recording | #26288 |
| `finish_cloud_audio_off` | cloud audio off (live lane): Finish finishes the recording with no STT call | #26296 |
| `finish_privacy_refused_fast_finish` | the owner turns sync off before fast finish: `privacy_blocked`, zero STT calls | #26344 |
| `late_sync_joins_published_card` | a device sync lands after the card it continues was published: it joins that card instead of becoming a second one | SCA-4537 |
| `home_paging_past_hidden_runs` | Home paged past runs of hidden rows shows every visible conversation once | #25721, #25725, #26193 |
| `speaker_owner_and_person_finish` | real voices (public LibriSpeech): the owner and an enrolled person, Finish while capturing; owner and person named, attribution high (`receipts: processed`) | speaker scenarios |
| `speaker_owner_absent` | an enrolled person and a stranger, the owner silent: no word labelled as the owner, the person named, the stranger unnamed (`receipts: processed`) | speaker scenarios |
| `speaker_partial_final_pass_keeps_voices` | three voices with short turns; the final pass ends partial (diarizer-gap words) and the conversation stays `resolved` on the resolver's voice ids | `BATCH_FINAL_PASS_KEEP_RESOLVED_ON_PARTIAL_ENABLED` |
| `stt_route_declared_unsupported_language_vendor`, `stt_route_declared_unsupported_language_gpu_refused` | STT routing for an owner without legacy sync: a multilingual-profile user who declares Japanese. Rule on: the vendor has the upload from admission, no probe. Rule off: one probe, refused on the GPU (the lab pins the route, not the recovery wait). Synthetic audio, inputs and language answer | `declared_unsupported_language_route` |

Turning a production incident into a scenario: [scenario/IMPORTER.md](scenario/IMPORTER.md).

### STT routing (which engine transcribes each recording)

By default an `audio_file` recording plays the cassette the scenario pins, so arms that route speech
differently transcribe identically. With `OMI_PIPELINE_LAB_STT_ROUTING=product` in the scenario or arm env,
`stt_routing/routing.py` routes each recording with production's own decisions under that arm's env
(production profile, then scenario env, then arm env): `batch_admission_language`, the sampled LID
(`probe_wav` + `LanguageDecision.parakeet_safe`) and `get_prerecorded_service` for the legacy path. The
recording then plays the cassette of the engine chosen. Capacity fallback is not modelled (see the module's
table).

- `OMI_PIPELINE_LAB_STT_ROUTING_INPUTS`: a JSON file with the user fields routing reads, each label's
  conversation fields and the owner's legacy sync mode (`{"user", "conversations", "default_conversation",
  "legacy_sync"}`). Real inputs are private (a path outside Git); a committed scenario names a synthetic file
  under `scenario/fixtures/stt_routing/`, relative to `backend/`.
- `legacy_sync` is `on` by default. With `draining` or `dark` nothing is refused to legacy: the upload is
  admitted and routed once from its declared language, as intake does. A known language Parakeet cannot serve
  goes to the vendor when it is admitted (`route_reason` `vendor:unsupported_language`, no probe). Anything
  else goes to the GPU; a `multi` upload there is probed once and, when the frozen verdict is not Parakeet's,
  the worker refuses it and a vendor transcribes it only after recovery (`gpu_refused:unsupported_language`).
  The refusal and the recovery are a label on the route: the lab does not model how long they take, so the
  words still land at the scripted `transcript_at`. The experiment `declared_unsupported_language_route` is
  read from the arm's `OMI_RELIABILITY_EXPERIMENTS`.
- A `recording` expectation can pin what routing decided: `route`, `route_reason`, `lid_probes`,
  `gpu_refused` (see `scenario/spec.py`). Scenarios `stt_route_declared_unsupported_language_vendor` and
  `stt_route_declared_unsupported_language_gpu_refused` are the experiment on and off for one upload.
- A committed synthetic LID answer for committed synthetic audio lives under `scenario/fixtures/lid/`
  (`<sha256 of the probe WAV>.json`); it is read when the lab root has no recorded answer for that probe.
- `OMI_PIPELINE_LAB_STT_ROUTE_CASSETTES`: JSON mapping a route (`parakeet`, `multilingual`) to the cassette pin
  that stands in for it, e.g. `parakeet_local` for production's GPU Parakeet.
- Legacy uploads keep each fixed piece's selected provider, model, and language. A route mapping supplies the
  stand-in provider/model; unless it explicitly pins a cassette language, that piece's detected language selects
  the cassette. When pieces differ, the lab splices the matching cassette words into their own time ranges.
- A routed engine with no provider/model pin (from the mapping or the route itself) is a miss, never a
  wildcard match.
- LID answers are recorded once per 30 s probe under `<lab root>/lid/` on a `--stt record-vendor` run with
  `OMI_PIPELINE_LAB_LID_KEY_FILE` (a 0600 key file) and `--stt-budget-usd`. Each probe reserves and settles its
  list price in `lid_ledger.json`. Answers are replayed after that. The self gate's later windows (Whisper-base
  in production) are classified locally by `stt_routing/self_lid.py` under `OMI_PIPELINE_LAB_MLX_PYTHON` (a
  venv with `mlx-whisper`) and cached under `<lab root>/self_lid/`. Every engine's cassettes are recorded
  beforehand, one pinned `record-*` pass per engine.
- Metric `stt_routing` (`stt_routing/compare_metrics.py`): recordings and audio per route, LID probes,
  recordings a GPU worker refuses and recordings sent to the vendor at admission, and with
  `OMI_PIPELINE_LAB_STT_REFERENCE` (a private per-audio reference, never an arm's own detector) the
  unsupported-language speech each arm sent to Parakeet.

The batch lane cannot play a multilingual cassette: the real worker refuses a window whose language Parakeet
does not support (`vad_windows` / `unsupported_language`), as production does before recovery. Route
multilingual audio through `sync` fragments.

## affected

`python -m testing.pipeline_lab affected [BASE..HEAD | BASE]` (default: the merge base with `origin/main` to
the working tree) maps every changed path to the scenarios worth running and the earliest day-replay stage
it can change, and prints the commands. Scenarios are named by `SCENARIO_TABLE` first (v3 runtime, Finish,
fast finish, visibility, the Home routes, the manual-finish hook, the production profile, the scenario harness
and view: every scenario; audio fixtures, cassette and lane code: the audio scenarios; the product's speaker code
(`utils/speakers/`, `utils/stt/speaker*`, `utils/stt/diarization*`, the resolver, the final pass,
`database/speaker_*`, `diarizer/final_pass.py`, `diarizer/embedding.py`, `config/*speaker*`) and
`speakers/`: the speaker scenarios plus every scenario whose measured reach holds the file; those paths map to
the `speakers` stage unless an earlier stage runs them), then by measured
reach: `scenario/reach.json` lists the backend files in which a function ran during each scenario. Refresh it
after adding a scenario or when a scenario's product path changes:

```bash
python -m testing.pipeline_lab scenario run --trace-calls --keep DIR
python -m testing.pipeline_lab scenario reach DIR      # rewrites scenario/reach.json
```

An unmeasured scenario is named for any file the scenario runner imports. Stages come from import closures
of each stage's driver, an explicit table, and a run-everything default for unmapped backend paths; paths
outside `backend/` reach nothing.

## Stage cache

A day replay caches each stage's output under the stage key (below). The ingest-lane stages key only the
code they run, so an unrelated change still hits. `discard` through `chat_index` are one unit: production
runs them in one `process_conversation` per conversation and the day stages after it on the same emulator
state, so the lab caches, restores and re-runs them together; `--from-stage notes` re-runs from `discard`.
Every run reports hit or miss, seconds and LLM calls per stage. `--llm-mode refresh` never takes a stored stage.

## Cache key

`keys.stage_key(stage, backend_tree=, inputs=, overlay=, model_config=, schema_version=)`
hashes exactly those fields. The **tree** hash of `backend/` (not the commit)
means refs with an identical backend share cache entries. The orchestrator feeds
each stage the corpus day hash, the selected pipeline (`classic` or `v3`) and every
earlier stage's output hash, so a change
upstream invalidates exactly the stages whose inputs changed. The commit sha,
run id, paths and wall clock are not inputs. Per-item keys inside a stage come
from `StageContext.item_key(item, inputs)`.

## Plugging in a stage (other lanes)

Add `testing/pipeline_lab/<your dir>/plugin.py`:

```python
def register(registry):
    registry.add_stage(NotesDriver())             # .stage = 'notes'; .run(ctx) -> StageResult
    registry.add_tool('corpus-add-day', add_day)  # add_day(ToolContext) -> dict | int
```

A driver may also define `schema_version`, `cacheable = False` (its effect is
emulator state that a cached manifest cannot restore), `inputs(ctx)` (extra key
inputs) and `restore(ctx, output)`. `ctx.run_arm(module, args)` runs product code
from the run's pinned worktree with the overlay env, and `ctx.env` already
carries `OMI_LLM_GATEWAY_URL` when the proxy is on. Missing plugins are skipped;
a plugin that fails to import is an error. `$OMI_PIPELINE_LAB_PLUGINS` adds more
modules (comma separated).

## LLM proxy

Point the backend's `OMI_LLM_GATEWAY_URL` at the proxy (`run --llm-upstream URL`
starts one per run). It keys each POST on method, path, the JSON body minus
`user`/`prompt_cache_key`/`safety_identifier`/`metadata`, and the feature and
Anthropic version headers. It serves hits byte for byte (SSE included), forwards
misses after reserving the worst case on the run ledger, and appends one
`llm_calls.jsonl` row per request. Modes: `record` (default), `replay` (miss =
HTTP 409, nothing sent) and `refresh` (always forward, overwrite). At the cap it
answers HTTP 402 `spend_cap_reached` with `x-should-retry: false`, so the SDKs
do not retry, and the run stops with exit 4.

Prices are estimates from a table (`--llm-prices FILE`, USD per million tokens:
`{"default_in", "default_out", "cached_factor", "by_model": {"substr": [in, out]}}`);
the gateway's rate card is authoritative.

Attribution (`llm_proxy/tagging.py`):

- per request, safe under fan-out: in the arm process call
  `install_httpx_tagging(proxy_url)` once, then wrap work in
  `with lab_tag('notes', conversation_id):`. Requests to the proxy carry
  `X-Pipeline-Lab-Stage` / `X-Pipeline-Lab-Conversation`. Wrap executor
  submissions in `carry_context(fn)`, since context vars do not cross
  `ThreadPoolExecutor.submit`.
- proxy-wide fallback, serial runs only: `set_session_tag(proxy_url, stage, conversation_id)`.

The proxy strips both headers before forwarding upstream.

## Command line

Run from `backend/`. Wrap heavy commands (`run`, `record-stt`) in the workspace's
`bin/omi-heavy run --`; do not wrap `serve` or `llm-proxy`.

```bash
python -m testing.pipeline_lab sample-run --json
python -m testing.pipeline_lab corpus list|show <day>|add-day ...
python -m testing.pipeline_lab run --day <day> --ref <ref> [--overlay overlay.json] \
    [--from-stage notes] [--stages a,b] [--budget-usd 5] [--llm-upstream URL] [--llm-mode record|replay|refresh]
python -m testing.pipeline_lab runs [--day <day>]
python -m testing.pipeline_lab show <run> [--conversation <id>] [--calls]
python -m testing.pipeline_lab verdicts list|export|add ...
python -m testing.pipeline_lab worktree ensure|tree-hash <ref>
python -m testing.pipeline_lab llm-proxy --run <run> --upstream URL [--port N]
python -m testing.pipeline_lab stages | doctor
python -m testing.pipeline_lab corpus add-day --snapshot DIR --date YYYY-MM-DD --timezone TZ [--audio-dir DIR]
python -m testing.pipeline_lab record-stt --day <day> --adapter prerecorded|parakeet_batch [--provider P] --model M --budget-usd N
python -m testing.pipeline_lab overlay from-runtime-env [--runtime-env ARM/backend/deploy/runtime_env.yaml] [--owner-uid-file F] --out overlay.json
python -m testing.pipeline_lab serve [--port 8765] [--allow-login LOGIN]
python -m testing.pipeline_lab view PATH [--port N]   # scenario run/compare dir, store root, or runs/<run id>
```

`run` also takes `--in-place` (run this checkout's backend unpinned, in a fresh process),
`--engine product|fake` (fake = hermetic plumbing check, no emulator) and
`--allow-lock-mismatch` (a lock drift between harness and arm otherwise fails closed).
Stages before `--from-stage` are restored from cache or skipped; `--from-stage discard`
starts from the stored production transcripts.

`make pipeline-lab ARGS="runs --json"` runs the same CLI from the repo root.
Every command takes `--json`. Exit codes: 0 ok, 2 refusal or error, 3 transport,
4 spend stop. A command whose engine is not registered fails with
`tool not registered: <name>`; a run with a stage that has no driver fails
before creating the run with `stage driver not registered: <stages>` (or skips
it with `--allow-missing`).

Overlay file (one schema): `{"name", "env": {...}, "model_config": {...}, "serving": {"NAME": true},
"gates": {"module:function": value}, "strict": false}`. Cohorts are pinned only through
`serving` (raw `*_SERVE_PERCENT` / `*_SERVE_UID_SHA256S` env is refused). Env values whose
names look secret are redacted in `run.json`. `model_config.stt` picks the cassettes the
`transcribe` stage plays: `{"adapter": "prerecorded"|"parakeet_batch", "provider", "model",
"language", "vocabulary", "sync_mode": "span"|"exact"}`.

`overlay from-runtime-env [--service backend-sync] [--owner-uid-file F] --out FILE`
builds an overlay from the ref's `deploy/runtime_env.yaml` production profile: the lab
clears the process env, so without it every flag takes its code default. `backend-sync` is
the default service because it runs the v3 reconcile task (outline, notes, derived effects).
Every serve decision is pinned (cohorts through the owner uid when given; the rest are
uid-independent), and uid allow-lists carry the owner's membership over to the lab uid; the
owner uid never reaches the overlay. Read the uid from a 0600 file, never the environment.

## Re-transcription preview (owner audio, one engine)

`retranscribe preview` runs one engine over an owner's recordings in a time window and writes what it said
next to what production stored: `python -m testing.pipeline_lab retranscribe preview --snapshot DIR
--audio-dir DIR --out DIR [--start ISO] [--end ISO] [--limit N] [--engine soniox|fake] [--key-file PATH]
--budget-usd N [--json]`. The engine is the product's multilingual batch client
(`utils/stt/soniox_batch.transcribe`, failover admission), so its keys come from the env it reads, set in the
process from a 0600 `SONIOX_API_KEY` file. Code: `retranscribe/` (`preview.py` orchestrates, `inputs.py` selects
recordings and checks WAV coverage, `engines.py` holds the Soniox adapter and a deterministic fake,
`report.py` writes outputs, `textstats.py` counts CJK characters and Latin words).

- **Selection:** recordings whose `recorded_start` falls in `[--start, --end)`, not discarded, with
  transcript segments. Audio is `<audio-dir>/<id>.wav`: mono PCM16 at 16 kHz. A missing WAV is counted, never
  an error. Recordings over 7200 s are skipped.
- **Spend:** each paid call reserves its rate-card cost (`config/rate_card_v2.json`, `transcription.soniox`) on
  `ledger.py` before it is sent. A call that provably created no paid transcription releases its
  reservation, any other failure keeps it. The budget refuses the next reservation: exit 4, with completed
  outputs written. Five engine failures in a row: exit 3. A cache hit costs nothing.
- **Cache:** `OUT/cache/<audio sha256>-<model>.json`. A rerun with the same audio and model makes no call.
- **Outputs:** `OUT/recordings/<id>.json`, `OUT/report.md` and `OUT/ledger.json` hold transcript text and
  ids (0600, in a 0700 directory). `OUT/summary.json` holds counts only, no text and no ids, and is the file to
  share. `OUT` must be outside every git worktree; the command refuses one that is inside.
- **Privacy:** the key is read by path inside the process and never printed, placed in argv or logged. The
  snapshot, audio and `OUT` stay outside git. Tests use synthetic WAVs, rows and a scripted engine, with no
  network.
- **Metrics:** CJK characters are Han, kana and Hangul. Latin words are runs of ASCII letters with an inner
  apostrophe. Joining puts no space between two CJK characters, one space wherever a Latin word meets another
  word or a CJK character, and none next to punctuation.

### Scoring against other recorders (`retranscribe score`)

When other devices or apps recorded the same conversation, `retranscribe score --references CSV
--reference-device NAME (2+) --system NAME=FILE.jsonl ... --start ISO --end ISO --out DIR [--anchor NAME]
[--coverage FILE.json] [--time-column C] [--naive-utc-offset H]` scores timed transcripts against them
(`reference_score.py`). A system file has one `[epoch seconds, text]` per line. The reference devices'
clocks drift by minutes over an hour, so each is first warped onto the anchor system's clock (10-minute
blocks, best offset within ±5 min, median-smoothed). All systems cut from the same audio share that clock,
so the alignment favours none of them.

- **Tokens:** lowercased Latin words and CJK character bigrams, so spacing conventions do not count.
- **Consensus recall:** per minute (±1 min), the share of tokens two references agree on that the system
  has. **Precision:** the share of the system's tokens found in any reference. F1 combines them.
- **Columns:** every system against all references and against each set that leaves one reference out,
  so a reference device itself is scored on the same column as the systems.
- **Covered view:** with `--coverage` (a JSON list of `[start, end]` epoch intervals where the Omi audio
  exists), the same scores over minutes with at least 45 s of audio, which separates capture gaps from
  recognition.
- **Outputs:** `OUT/scores.json` (0600 directory) holds scores only, no text. Inputs stay outside git.

## Worktrees

`worktree ensure <ref>` creates or reuses a detached checkout
`pipeline-lab-<sha12>` under `$OMI_PIPELINE_LAB_WORKTREES` (default
`$OMI_WORKTREES/omi`, else `/Volumes/Ephemeral/scratch/worktrees/omi`), using the
`git` on PATH. It refuses anything under `~/workspace`, and before every use it
checks that HEAD is the pinned sha and `backend/` is unmodified. Arms run on the
harness interpreter. `check_lockfile` fails closed when the arm's dependency lock
differs from the harness's.

## Tests and smoke

```bash
cd backend
for f in tests/unit/test_pipeline_lab_*.py; do python -m pytest "$f" -q; done   # one process per file, as CI
testing/pipeline_lab/stack/run_chain_smoke.sh   # LOCAL-STACK SMOKE: emulator + redis on 8295/6391, synthetic day
FS_PORT=8296 REDIS_PORT=6392 SMOKE_MODULE=testing.pipeline_lab.v3.smoke \
  testing/pipeline_lab/stack/run_chain_smoke.sh [--ref SHA]   # the same for a synthetic v3 day
```

`test_pipeline_lab_integration_e2e.py` drives the CLI end to end on a synthetic snapshot with
the fake engine; the smoke runs the real product chain against a Firestore emulator.

For concurrent day replays on one emulator stack, export a different
`OMI_PIPELINE_LAB_PROJECT_ID` (beginning with `demo-`) and
`OMI_PIPELINE_LAB_REDIS_DB` in each replay process. Both processes can use the
same Firestore and Redis ports. Each replay resets its lab user's state before
seeding the day, so reserve each project and database until its replay exits.
For a base/head timing comparison, launch each command from its own revision's
`backend/`: the launcher supplies the lab harness and `--ref` selects the
product code.

## Runbook: replay a real day (lead, on the lab host)

Private paths are environment variables; nothing below goes in git.

```bash
export OMI_PIPELINE_LAB_ROOT=/Volumes/Ephemeral/pipeline-lab          # 0700, outside git
export OMI_PIPELINE_LAB_VERDICTS=~/.local/share/pipeline-lab/verdicts
export SNAPSHOT_DIR=...      # a fetch-owner-audio snapshot taken at or after the day
export AUDIO_DIR=...         # optional: <conversation_id>.<ext> clips of that day
export DAY=YYYY-MM-DD TZ=America/Los_Angeles
HEAVY=<workspace>/bin/omi-heavy
cd backend

# 1. Corpus day (local files only, never the network)
python -m testing.pipeline_lab corpus add-day --snapshot "$SNAPSHOT_DIR" --date "$DAY" --timezone "$TZ" \
    --audio-dir "$AUDIO_DIR" --json

#    A v3 export beside the snapshot (v3/prod_export.py, read-only, owner guard injected by path) adds the
#    day's recordings and production's v3 conversations; runs then replay v3 under the production overlay.

# 2. Production flags at the ref under test (owner uid from a 0600 file: cohorts and allow-lists; never written)
python -m testing.pipeline_lab worktree ensure "$REF" --json      # pinned arm; its runtime env is the source
python -m testing.pipeline_lab overlay from-runtime-env --runtime-env "$ARM/backend/deploy/runtime_env.yaml" \
    --owner-uid-file "$UID_FILE" --out "$OMI_PIPELINE_LAB_ROOT/overlays/prod.json" --json

# 3. Local stack: Firestore + Auth emulators, Redis, Typesense (dev-up ports 8085/9099/6380/8108)
make dev-up            # or point FIRESTORE_EMULATOR_HOST / OMI_PIPELINE_LAB_REDIS / _TYPESENSE elsewhere

# 4. Run with a budget against the real gateway (proxy cap; exit 4 at the cap). The gateway credential
#    comes from your env only; the product inside the lab holds a placeholder.
export OMI_PIPELINE_LAB_UPSTREAM_TOKEN=...   # e.g. from the dev gateway's service token reference
$HEAVY run -- python -m testing.pipeline_lab run --day "$DAY" --ref <branch|sha> \
    --overlay "$OMI_PIPELINE_LAB_ROOT/overlays/prod.json" --from-stage discard \
    --llm-upstream "$OMI_LLM_GATEWAY_URL" --budget-usd 5 --json
#    re-run after a change: same command; unchanged calls are served from cache/llm
#    replayed transcripts: record-stt first (billable, capped), then add model_config.stt to the overlay

# 5. Inspector over the tailnet (loopback bind; tailscale serve, never funnel)
python -m testing.pipeline_lab serve --port 8765 --allow-login "$TAILNET_LOGIN" &   # stop it by PID when done
tailscale serve --bg --https=8765 http://127.0.0.1:8765
```
