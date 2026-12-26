# Are Omi's notes, tasks and memories good?

446 invented conversations in twelve languages with the right answer written down, and a scorer that sends a model's
output through the code that saves it. What the model gets right and the product then drops counts as lost.

Run from `backend/`:

```bash
python -m evals.notes_quality check                       # load every conversation, name what is wrong; free
python -m evals.notes_quality selftest [--quick]          # score built right, wrong and empty answers; free
python -m evals.notes_quality estimate                    # calls, tokens and price of a real run; free

python -m evals.notes_quality score base.jsonl            # judged by words, without a model; free

export OMI_LLM_GATEWAY_URL=http://127.0.0.1:<port>        # a port-forward to the gateway
python -m evals.notes_quality record base.jsonl --token-file <file> --budget-usd 3      # about $1.91
python -m evals.notes_quality score base.jsonl --judge model --token-file <file> --budget-usd 3 --problems   # $1.75
python -m evals.notes_quality record new.jsonl --model omi:auto:<lane> --token-file <file> --budget-usd 3
# exit 1 when the second is worse
python -m evals.notes_quality score base.jsonl new.jsonl --judge model --token-file <file> --budget-usd 5
```

The token file is yours alone (mode 0600). `OMI_LLM_GATEWAY_SERVICE_TOKEN` is used without a file only when
`OMI_LLM_GATEWAY_URL` is an HTTPS address, and it is never sent to another one.

The gateway answers on lanes, not bare model names. By default each step uses the lane the product uses for it, so the
model and its reasoning setting are the ones people get; `--model` puts every step on one other lane.

So one run is estimated at about **$3.70** (858 calls to record, at most 892 to judge), without calls that are asked
again. The first real run, on 2026-12-25, was charged $2.15 (857 and 846 calls). The estimate uses the dearest band of the
gateway's rate cards. `--budget-usd` is the limit for one command: a call is sent only when its worst case still fits, and
the same command goes on from there. Judge answers are kept, so scoring again is free. `--only ja ru-zarema` takes a part.
The default judge (`--judge anchors`) looks for the words in `match`, which is coarse, so use it for development and not
to compare models.

## What is in it

- 240 conversations from 30 seconds to three hours: calls, meetings of two to eight, doctors, shops, family, driving,
  lectures, self-talk, TV in the background, two languages at once, bad transcription, voices without names. English has 34;
  Chinese, German, Russian, Spanish and Japanese have 26 each; Arabic, French, Hindi, Italian, Korean and Portuguese 12
  or 13. Some have nothing worth keeping.
- 8 people with 20 linked conversations each over two months (`data/people/`), whose facts change, repeat and contradict
  each other. `beliefs` say what is true at the end and what no longer is.
- 46 shorter English conversations (`en-days-*`) taken over from `evals/memory_accuracy` and `testing/summary_lab`.
- `same_everywhere.yaml`: one conversation written in all twelve languages, to compare the languages with each other.

[`GUIDE.md`](GUIDE.md) says how to write a conversation and its answer.

## What is scored

Notes, tasks, memories and who said what, each 0 to 100; the rules are at the top of `score.py`. The table shows the
model's answer before and after saving, and the difference is what the product lost. Languages weigh the same whatever
their number of conversations. The scorer uses no word lists of any language: words are compared by the answer's own
`match`, by code that treats all scripts alike, or by the judge model.

`selftest` builds answers whose score is known. After the last change to the data:

| answer | notes | tasks | memories | who | after saving, all |
|---|---|---|---|---|---|
| right | 100 | 100 | 100 | 100 | 98.8 |
| empty, or an empty note | 0 | 0 | 0 | 0 | 1.0 |
| half of the key points | 66 | 100 | 100 | 100 | 90.3 |
| wrong dates | 100 | 70 | 100 | 100 | 91.2 |
| tasks given to the wrong person | 100 | 0 | 100 | 100 | 73.8 |
| others' facts pinned on the owner | 94 | 100 | 53 | 42 | 71.7 |
| speakers swapped | 95 | 100 | 100 | 24 | 78.4 |
| the `never` claims stated | 23 | 100 | 3 | 100 | 56.5 |
| things nobody said | 89 | 56 | 40 | 100 | 76.3 |
| written in another language | 0 | 61 | 100 | 0 | 39.3 |
| memories whose quote is not in the transcript | 100 | 100 | 100 | 100 | 74.7 (memories 0) |

It fails when a right answer is below 100 in any language, when a mistake does not cost what it should in each language, or
when the conversation that is the same in all languages does not get the same score in all of them, before or after saving.
The 1.0 of an empty answer comes from very short recordings that the product titles from their own words.
The table was made with the fix for quotes in Japanese, Chinese and Korean. Without it saving refuses the memories of those
three languages, and `selftest` says so.

A right answer loses 1.2 points in saving. The reasons are product rules, not chance: no memories from a recording in which
the owner says little; a changed number that contradicts a saved memory is not saved; a quote of one or two words does not
prove a memory; and background TV of 100 words or more gets a note even when the model says to throw it away.

## How the answers were checked

Each answer was written with its conversation. Then a second writer answered from the transcript alone, and a third pass
read both and settled every difference: 493 changes, 960 kept as they were. Before settling, the second writer had found
97% of the first one's tasks (same owner 99%, same date 96%), 95% of the facts, 89% of the facts about others and 98% of the
key points, but only half of the "who said it" entries, where there is much to choose from. The second writer also listed
more facts than the first. Pairing was by words or a shared quote, which is generous. Things careful readers disagree about
are now `optional`: neither asked for nor wrong. Scored against the final answers with the anchor judge, the second
writer's independent wording gets 96.6 of 100, which is roughly what a very good answer can expect from that judge.

## What this cannot tell

- AI agents wrote and checked all of it. No native speaker has read it; lines in smaller languages mixed into some
  conversations (Quechua, Tatar, Igbo, Yoruba, Tagalog and others) are the least certain.
- It starts from a transcript, so it says nothing about transcription or speaker recognition themselves.
- It runs the one-shot note writer and the first memory step. The later step that merges memories is not run, so old facts
  can stand beside new ones; the table counts them apart from the score.
- The three-hour recordings are sparse: hours on the clock, not hours of text.
- `match` words can miss an unusual but right wording, or let a wrong sentence pass that also contains "not" or "before".
  The judge model decides in a real run, and it is not steady: judging one recording twice moved the average of an area by
  up to 1.5 points, of one language by up to 10, and changed 11 to 27% of the conversations. Judge both sides more than
  once before believing a small difference, and do not compare single languages.
- The built answers label every memory `general`, so `selftest` does not see what the product does with one the model labels
  `sensitive`: it is stored and hidden from the owner. In the first real run that was 609 of the 1,078 that passed every
  other check.
- The dates of tasks follow the answer, but the product's prompt says to leave the date out when nobody said an hour. A
  task without its date gets half, so a model that obeys the prompt loses points. In the first real run every one of the
  336 date marks was an empty date and none was a wrong one; counting them as right moves tasks from 38 to 52.
