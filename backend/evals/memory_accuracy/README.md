# Memory accuracy eval

Scores what Omi's memory extractor gets right about a person's day: the facts it keeps, the facts it must not
keep, and who each fact is about. It runs the production extractor (`utils/llm/working_observations.py::
extract_l1_memory_archive_items_from_text`, with the owner-safe renderer `memory_transcript_from_segments`) on
labeled days, so a prompt, schema or model change can be measured before it ships.

This eval makes no product changes. Every day, person, conversation and label is invented. Nothing reads
Firestore, the LLM gateway or any account: the model client is injected and route-outcome persistence is off.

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
| `claude_cli.py` | model client that runs a logged-in Claude Code CLI, for runs without an API key |
| `notes_arm.py`, `notes_run.py` | the production notes agent on each conversation, scoring its action items live |
| `run.py`, `compare.py`, `report.py` | run an arm, compare two runs, render a report |
| `baseline/` | Sonnet baseline and a Haiku run: predictions, results, reports, a real compare |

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
`--judge claude-cli`. A cache miss in cache-only mode leaves the trap candidate unconfirmed. Reports show
the miss count, and compare requires verdicts for every candidate when the trap judge is enabled.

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
python -m evals.memory_accuracy.notes_run --provider claude-cli --model sonnet   --save-predictions /tmp/pred_notes.jsonl --out /tmp/results_notes.json
```

## Run it

From `backend/`, in the backend venv.

```sh
# Offline: re-score the checked-in baseline predictions. No network, no keys.
python -m evals.memory_accuracy.run --arm replay --out /tmp/replay.json

# Live, production provider family (OpenAI-compatible): the model is gpt-6-luna by default.
OPENAI_API_KEY=... python -m evals.memory_accuracy.run --arm l1 --provider openai \
  --judge claude-cli --save-predictions /tmp/pred.jsonl --out /tmp/candidate.json --label "what changed"

# Live, without an API key: a logged-in Claude Code CLI as the model.
python -m evals.memory_accuracy.run --arm l1 --provider claude-cli --model sonnet --judge claude-cli \
  --save-predictions /tmp/pred.jsonl --out /tmp/candidate.json

# Exit 1 on regression, 0 on a passing comparison, 2 if the comparison is refused.
python -m evals.memory_accuracy.compare evals/memory_accuracy/baseline/results.json /tmp/candidate.json

# Markdown report with the worst conversations.
python -m evals.memory_accuracy.report /tmp/candidate.json --out /tmp/REPORT.md
```

`compare` flags a drop of more than 3 points in keep or critical recall, 5 in precision, a rise of more than 2
points in trap hit rate, more than one new wrong-subject memory, or any new extraction error, and lists the facts
newly missed and traps newly hit. It exits 2 if the scored datasets differ (including a subset run against a
full run), either run has unresolved trap judge cache misses, or the runs share no condition.

Tests: `tests/unit/test_memory_accuracy_eval.py` is hermetic and runs in the normal backend unit selection. It checks
the dataset against `manifest.json`, the pipeline transform, the matcher on planted cases, the production extractor
with an injected fake model, and the replay, compare and report round trip.

## Baseline

The production extractor and prompt, with Claude as the model through the CLI. Production uses gpt-6-luna, so
these numbers are a reference point for the harness, not production's accuracy.

| | Sonnet clean | Sonnet pipeline | Haiku clean | Haiku pipeline |
|---|---|---|---|---|
| Keep recall | 98.6% | 95.0% | 92.9% | 92.9% |
| Critical recall | 100% | 96.2% | 100% | 96.2% |
| Precision | 49.8% | 50.4% | 53.0% | 52.0% |
| Distinct precision | 64.1% | 65.0% | 68.2% | 62.4% |
| Noise rate | 28.0% | 27.1% | 24.7% | 31.4% |
| Duplicate rate | 22.2% | 22.6% | 22.3% | 16.7% |
| Trap hit rate | 0.0% | 1.5% | 0.0% | 3.1% |
| Wrong subject | 0 | 1 | 0 | 3 |
| Memories written (141 gold) | 279 | 266 | 247 | 252 |

What it shows:

1. Recall is high. Precision is about 50% for two reasons of similar size. About 22% of memories restate a fact
   already kept (distinct precision is 64% without them). About 28% are noise, almost all of it memories no label
   covers. The calibration review found some of those are durable facts missing from gold, so part of that noise is
   label coverage, not extractor error.
2. Transcription and diarization damage is where the traps and misattributions come from. On the clean script
   neither model wrote a trap. On the pipeline transcript, a contact's line merged into the owner's voice became an
   owner fact ("Tomás is going down to three nights a week" was his coworker's), and the damaged transcript led to Sam's
   sister's wedding being filed under Maya.
3. `compare` on Haiku against Sonnet exits 1: keep recall falls 5.7 points on clean, and the pipeline condition
   gains new trap hits and wrong-subject memories. The full output is `baseline/COMPARE_haiku_vs_sonnet.txt`.

Action items, live from the production notes agent (Sonnet only):

| | clean | pipeline |
|---|---|---|
| Owner's tasks found on the task list | 94.7% (36 of 38) | 71.0% (27 of 38) |
| Task list precision | 70.6% | 62.8% |
| Other people's commitments found in open loops | 100% (20 of 20) | 100% |
| Other people's tasks put on the owner's task list | 0 | 0 |
| Owner accuracy | 100% | 95.9% |
| Found with a gold date but no date set | 27 | 21 |

1. On the clean script the notes agent gets the owner's tasks and keeps other people's commitments off the task
   list. On the pipeline transcript the owner's task recall drops 24 points. Some of that is the damage itself: when
   Maya's "I'll ask Tomasz" line is merged into another speaker, it comes back as a commitment by "unknown" instead of
   her task. Some is run-to-run variance, since each condition is one run.
2. Dates are rarely set: 27 found items have a gold date but came back without one, because the notes prompt only
   sets `due_at` for an explicit date and time. It set 2 dates across 51 task-list items on the clean run, both right.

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

Scoring: 47 matcher decisions from the Sonnet baseline were reviewed one by one and recorded in
`labels/match_review.jsonl` (`python -m evals.memory_accuracy.calibration`). The matcher was tuned while reading
these same Sonnet and Haiku runs, so these numbers are in-sample. They show the matcher does what the review says,
not how it will do on a new model's output.

1. Trap candidates: the word matcher alone was right on 2 of 7, and with the judge 7 of 7 (n=7). Without the judge
   the trap rate is overstated. The cached verdicts come from Sonnet, the same model as the baseline extractor.
2. Keep matches: 28 of 29 right. The one miss credited a memory to the wrong neighbouring fact.
3. Unlabeled memories: 10 of 10 really were not covered by a label, and 3 of those are durable facts that could be
   added to gold.

A memory only counts as wrong subject when its wording matches the gold fact closely. Turning that floor off changes
5 decisions across both runs: 3 unrelated memories (correctly unlabeled) and 2 where the Bilbao gift is filed under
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
3. The trap judge is itself a model (Claude Sonnet for the cached verdicts). It decides only trap candidates the
   matcher already proposed, never recall or subject, and the calibration file checks it.
4. The baseline in `baseline/` was produced with Claude through the CLI, not production's gpt-6-luna. Rerun with
   `--provider openai` for the production number.
5. Gold was drafted with Claude and checked by a blind second pass from a separate Claude instance (`labels/`).
   Three of the ten days are hand checked. It is not real data, and a few hundred labels cannot rank close prompts:
   use it to catch regressions, not to pick winners.
