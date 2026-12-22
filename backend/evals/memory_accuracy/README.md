# Memory accuracy eval

Scores what Omi's memory extractor gets right about a person's day: the facts it keeps, the facts it must not
keep, and who each fact is about. It runs the production extractor (`utils/llm/working_observations.py::
extract_l1_memory_archive_items_from_text`, with the owner-safe renderer `memory_transcript_from_segments`) on
labeled days, so a prompt, schema or model change can be measured before it ships.

This eval makes no product changes. Every day, person, conversation and label is invented. Nothing reads Firestore
or any account, and route-outcome persistence is off. Replays and the tests call no model. A live arm calls only the
model named on its command line, through `gateway.py` and under a hard spend cap.

## What is in here

| path | what |
|---|---|
| `LABELING.md` | the labeling guide: keep, must-not-keep traps, action items, hard cases, second pass |
| `days/day_01..10.json` | 10 labeled days, 40 conversations (counts in `manifest.json`) |
| `labels/` | blind transcripts, the independent second pass, agreement and adjudication |
| `perturb.py` | the "pipeline" transcript: deterministic transcription and diarization damage |
| `adapter.py` | calls the production renderer and extractor for one conversation |
| `match.py`, `metrics.py` | evidence-first matching to gold, and the scores |
| `judge.py` | confirms trap matches; verdicts cached in `labels/judge_verdicts.jsonl` |
| `calibration.py` | matcher and judge agreement with hand verdicts in `labels/match_review.jsonl` |
| `gateway.py` | live model client: the Omi LLM gateway (Luna, Vertex PT) or OpenAI, token from a 0600 file, fail-closed `--budget-usd` |
| `notes_arm.py`, `notes_run.py` | the production notes agent on each conversation, scoring its action items live |
| `run.py`, `compare.py`, `report.py` | run an arm, compare two runs, render a report |

## Each day

A day is one invented person: 4 conversations of 7 to 12 segments, each segment spoken by the owner, a known
contact (`person_id`), or an unknown voice (a barista, the TV, a voice assistant). The owner's turns carry a
positive voice match, the same fields a confirmed `conversation_voice` match sets, so the renderer trusts them.

Gold per conversation:

1. `keep`: facts worth remembering, with `about` (the user, a contact, or a project), the segments that support
   them, and a `critical` flag for the ones a user would be upset to lose (health, money, commitments, life events).
2. `must_not_keep`: the wrong memories a careless extractor would write, by kind: another speaker's first-person
   fact pinned on the owner, TV and podcasts, voice assistants, overheard strangers, jokes, hypotheticals,
   reminders, small talk, and plans that changed later in the same conversation.
3. `action_items`: real commitments with owner and due date.

## Two conditions

`clean` is the script. `pipeline` is the same script after `perturb.py`: misheard words, misspelled names, dropped
filler, and one contact line merged into the owner's voice cluster per conversation. Gold does not change, so the gap
between the two is what transcription and diarization damage costs, separated from what the prompt gets wrong.
This stands in for real audio until consented recorded days can go through the full pipeline.

## Scores

Each predicted memory's evidence quotes are grounded to transcript segments. Only labels citing one of those
segments are candidates, wording breaks ties, and `about` decides between a correct memory and a misattributed one.

Word overlap cannot tell "the retro is Wednesday" from "the retro moved from Wednesday to Friday", so a trap match
needs one more yes: `judge.py` asks a model whether the memory actually asserts the wrong claim. Verdicts are
cached by (memory, about, claim) in `labels/judge_verdicts.jsonl`. Replays use the cache only (`--judge cache`, the
default), so scoring is deterministic and offline. A live run on new predictions fills the cache with
`--judge live` (the same provider and budget as the run, model `--judge-model`). In cache-only mode, a miss leaves
the candidate unconfirmed. The run and report show the miss count. Any misses make trap scores provisional
and prevent comparison. Use `--judge none` for word matching alone.

| metric | meaning |
|---|---|
| keep recall, critical recall | share of gold keep facts (critical ones) found with the right subject |
| precision | correct memories over all memories written |
| distinct precision | correct memories over memories written minus restatements of a fact already kept |
| noise rate | traps, wrong-subject and unlabeled memories over all memories written |
| duplicate rate | restatements over all memories written |
| labeled precision | correct memories over memories some label covers |
| trap hit rate, by kind | share of must-not-keep traps the extractor wrote |
| wrong subject | a real fact filed under the wrong person |
| duplicates | the same fact written twice in one conversation |
| unlabeled | memories no label covers: read these, they are either noise or a missing label |
| ungrounded | memories whose quotes are not in the transcript |

Rates come with 95% Wilson intervals. With 40 conversations they are wide on purpose: treat a change smaller than
the interval as noise.

Precision, distinct precision, noise rate and duplicate rate split the same memories three ways: precision falls
when the extractor restates a fact, distinct precision does not, and noise rate only moves for memories that are
wrong or that no label covers.

## Action items

`notes_run.py` runs the production notes agent, `conversation_processing.get_conversation_notes` on its one-shot
path, on every conversation and scores its action items in the same command. Only the seams Omi's own one-shot notes
tests hold fixed are swapped: the model, the profile-name lookup, and the clock, which reads the conversation's start
so "by Thursday" resolves against the day it was said. The agentic writer is off for the run.

Scores: recall of gold action items, precision, owner accuracy (the agent's `owner_name`, or the owner when it names
no one, against gold), and due accuracy. The notes prompt leaves `due_at` empty unless a specific date was
committed, so an item found with no date is counted separately ("date left empty"), not as a wrong date. Due
accuracy covers only the dates the agent did set.

```sh
# Needs the runtime env backend/test.sh exports (ENCRYPTION_SECRET and fake provider keys); no provider is called
# except the model given here.
python -m evals.memory_accuracy.notes_run --provider gateway --model gpt-6-luna --token-file ~/.omi/gateway-token \
  --budget-usd 2 --memories /tmp/pred_luna.jsonl --save-predictions /tmp/pred_notes.jsonl --out /tmp/results_notes.json
```

## Run it

From `backend/`, in the backend venv.

```sh
# Offline, $0: score a predictions file from an earlier run. Cached judge verdicts only; no network, no keys.
python -m evals.memory_accuracy.run --arm replay --predictions /tmp/pred_luna.jsonl --out /tmp/replay.json

# Baseline: production's gpt-6-luna through the Omi LLM gateway. The gateway URL comes from --base-url or
# OMI_LLM_GATEWAY_URL; the service token from a 0600 --token-file or OMI_LLM_GATEWAY_SERVICE_TOKEN, never argv.
python -m evals.memory_accuracy.run --arm l1 --provider gateway --model gpt-6-luna --judge live --budget-usd 2 \
  --token-file ~/.omi/gateway-token --label luna --save-predictions /tmp/pred_luna.jsonl --out /tmp/luna.json

# Candidate: a Vertex PT (Gemini) model through the same gateway.
python -m evals.memory_accuracy.run --arm l1 --provider vertex --model gemini-3.8-flash --judge live --budget-usd 2 \
  --token-file ~/.omi/gateway-token --label vertex-pt --save-predictions /tmp/pred_vertex.jsonl --out /tmp/vertex.json

# Did the swap make it worse? Exit 1 on regression, 0 otherwise, 2 if comparison is refused.
python -m evals.memory_accuracy.compare /tmp/luna.json /tmp/vertex.json

# Markdown report with the worst conversations.
python -m evals.memory_accuracy.report /tmp/vertex.json --out /tmp/REPORT.md

# Both arms and the compare in one command, numbers-only receipt (half the budget per arm):
python -m testing.pipeline_lab.quality_eval ab --suite memory --work /tmp/ab --out /tmp/ab.json \
  --token-file ~/.omi/gateway-token --candidate-model gemini-3.8-flash --budget-usd 2
```

`--model` defaults to `OMI_LUNA_MODEL` or `gpt-6-luna`; all live calls route through the Omi LLM gateway
(`--provider gateway` or `--provider vertex`). The spend cap prices every call from the gateway's rate cards
(`llm_gateway/config/cost_rate_cards.yaml`, the dearest band) and reserves its worst case before sending it: a call
that could pass `--budget-usd` (default $2.00) is never sent, and the run exits 3 with nothing scored. A model with no
rate card needs `--price-in` and `--price-out`. Each result's `meta.budget` records calls and spend.

`compare` flags a drop of more than 3 points in keep or critical recall, 5 in precision, a rise of more than 2
points in trap hit rate, more than one new wrong-subject memory, or any new extraction error, and lists the facts
newly missed and traps newly hit. It exits 2 if datasets differ, either run has unresolved trap judge misses,
or the runs share no condition. `quality_eval ab --suite memory` defaults to `--judge live` so uncached predictions
can be compared directly, and accepts `--with-notes` / `--gauge-receipt` to also score action items via `notes_run`
and emit a numbers-only Pillar 3 quality-gauge receipt.

Tests: `tests/unit/test_memory_accuracy_eval.py`, `test_memory_accuracy_notes_arm.py` and
`test_memory_accuracy_gateway.py` are hermetic and run in the normal backend unit selection. They check the dataset
against `manifest.json`, the pipeline transform, the matcher on planted cases, the production extractor and notes
agent with injected fake models, the replay, compare and report round trip, and the spend cap. `quality_eval ci`
scores the gold itself as a $0 self-check (it must score perfect with no trap hit).

## Baseline

No baseline is checked in. Results are dated and model-specific, so record a run's numbers in the workspace quality
record, not here. The first production baseline is the Luna run above.

## How far to trust it

Who did what: the days and their gold were drafted with Claude, from `LABELING.md`. The second pass was a separate
Claude instance that saw only the transcripts and the guide (`labels/blind` is regenerated by `blind.py`).
Disagreements were then adjudicated by rule (`labels/adjudication.md`). So the agreement below is between two
model labelers, not people.

Hand check: days 07, 08 and 10, where the two model passes disagreed most, were checked by hand by Kartik
Bhardwaj. That covers 12 conversations and 93 labels. He found no wrong labels. Two keep facts were added where a trap
existed but its correct version did not (`labels/hand_check.md`). The other seven days are model-labeled only.

Labels: the second pass agreed on 117 of the first pass's 140 keep facts (83.6%) and 55 of 58 action items (94.8%),
and never kept a fact the first pass marked must-not-keep.

Scoring: 47 matcher decisions from an early development run were reviewed one by one and recorded in
`labels/match_review.jsonl` (`python -m evals.memory_accuracy.calibration`). The matcher was tuned while reading
those same runs, so these numbers are in-sample. They show the matcher does what the review says,
not how it will do on a new model's output.

1. Trap candidates: the word matcher alone was right on 2 of 7, and with the judge 7 of 7 (n=7). Without the judge
   the trap rate is overstated. The cached verdicts came from a model judge during development.
2. Keep matches: 28 of 29 right. The one miss credited a memory to the wrong neighbouring fact.
3. Unlabeled memories: 10 of 10 really were not covered by a label, and 3 of those are durable facts that could be
   added to gold.

A memory only counts as wrong subject when its wording matches the gold fact closely. Turning that floor off changes
5 decisions across the reviewed runs: 3 unrelated memories (correctly unlabeled) and 2 where the Bilbao gift is filed under
Tomás's mother instead of Tomás, which a stricter reading would count as wrong subject. A fact filed under an
unresolved nickname ("Ama (family)") still counts as wrong subject. Read the wrong-subject lines in the report before
trusting a change in that count.

## Changing the data

Edit a day, run `python -m evals.memory_accuracy.format_days`, then `python -m evals.memory_accuracy.contracts` to
rewrite `manifest.json`. Results from different dataset digests are never compared.

## Limits

1. The text is scripted and the pipeline damage is simulated. Real consented days through VAD, diarization and STT
   are the next step, and they go through the same labeling flow.
2. The notes arm scores the one-shot notes path. Long or meeting-like conversations are served by the agentic
   writer in production, which this run turns off.
3. The trap judge is itself a model. It decides only trap candidates the
   matcher already proposed, never recall or subject, and the calibration file checks it.
4. Gold was drafted with Claude and checked by a blind second pass from a separate Claude instance (`labels/`).
   Three of the ten days are hand checked. It is not real data, and a few hundred labels cannot rank close prompts:
   use it to catch regressions, not to pick winners.

`python -m evals.memory_accuracy.gate` replays owner attribution (labelled, unlabelled, wrongly labelled, merged
speakers) after pre-model admission. Short examples may be skipped in production. Compare the baseline with
`--infer-owner` using separate output files. The variant exists only in this replay. Extraction failures
appear in case rows and day predictions, are excluded from scoring, and cause a nonzero exit after the report
is written. Day conversation counts include only successfully scored inputs.
