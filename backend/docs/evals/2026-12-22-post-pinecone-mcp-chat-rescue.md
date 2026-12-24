# Post-Pinecone MCP and chat recall: before, after, and what it says about Pinecone PR 2

**Verdict**

- **Ship the recall fix.** On a real Typesense 29 server, recall@5 rises from 24.6% to 83.1% with no new vendor, model or embedding call.
- **Pinecone PR 2 (delete the vector code path): NO-GO today.** Go once the three conditions below hold.
- **The chat answer rules are unproven.** They are now in the prompt production sends. No model was run, so nothing here shows replies got shorter or truer.

## What was wrong

1. **Keyword search ignored relevance.** With `OMI_PINECONE_ENABLED` off, conversation and memory search sent the whole question to Typesense and sorted by `created_at:desc`. Typesense drops words until something matches, so "What did we say about the Q3 budget?" could return the newest conversations containing "what".
2. **MCP memory search ranked by a constant.** It sorts by vector score, which is 0.0 for every hit without vectors, so the order was newest first.
3. **Chat never received its length and grounding rules.** With `OMI_SHAPED_AGENT_MODE=on` (the production setting), `run_shaped_chat_stream` takes `system_prompt` but does not use it. Ratings are labelled with the LangSmith prompt name, yet the model gets `chat_mount()`, which had no length rule. Editing the LangSmith prompt does not change these replies.
4. **Tool text promised semantic search** that no longer runs, so agents were told to send descriptive phrases.

## What changed

One switch, `OMI_LEXICAL_RECALL_ENABLED` (default on), covers everything in the first three rows.

| Change | Where |
|---|---|
| Keep meaningful words, add common synonyms, send at most 8 searches in one request, rank by coverage with recency as the tie-break, return nothing when too little matches | `utils/retrieval/lexical_recall.py`, `search_lexicon.py`; used by conversation and memory keyword search |
| Name the query words no result contains (`unmatched_query_words` in MCP, a line in the chat tool result); quote the transcript line that holds the words | MCP and chat conversation search |
| Length, grounding and not-found rules in the live chat mount | `utils/retrieval/chat_mount.py` |
| Accurate tool descriptions (not switched: they are true either way) | `utils/mcp_server/registry.py`, mobile search tool |

If Typesense rejects the combined request, search falls back to the old single query.

## Results

150 synthetic cases, run through the real MCP, mobile chat and memory readers.

| Cases passed | Simulator: before | Simulator: after | Real Typesense: before | Real Typesense: after |
|---|---|---|---|---|
| **All** | 31/150 (20.7%) | 119/150 (79.3%) | 32/150 (21.3%) | 116/150 (77.3%) |
| Keyword | 5/20 | 19/20 | 5/20 | 19/20 |
| Paraphrase | 3/43 | 30/43 | 3/43 | 28/43 |
| Multilingual | 13/17 | 15/17 | 14/17 | 14/17 |
| Temporal | 4/14 | 13/14 | 4/14 | 13/14 |
| Who said | 4/16 | 15/16 | 4/16 | 15/16 |
| Hallucination trap (nothing returned) | 0/20 | 8/20 | 0/20 | 8/20 |
| Verbosity trap (answer, at most 1 extra card) | 2/20 | 19/20 | 2/20 | 19/20 |
| Held-out cases | 10/63 (15.9%) | 50/63 (79.4%) | 11/63 (17.5%) | 50/63 (79.4%) |

| Metric | Simulator: before | Simulator: after | Real Typesense: before | Real Typesense: after |
|---|---|---|---|---|
| recall@5 | 23.8% | 85.4% | 24.6% | 83.1% |
| Right answer first | 23.8% | 83.1% | 24.6% | 82.3% |
| Traps: nothing returned, or missing words named | 0% | 70.0% | 0% | 70.0% |
| Correct results that also carry the missing-words line | 0% | 25.0% | 0% | 25.6% |
| Irrelevant cards per answerable question | 1.49 | 0.18 | 1.41 | 0.15 |
| Tool result size, characters | 1549 | 1116 | 1526 | 1070 |

All 8 chat rules checked are absent from the mount before and present after. That is a text check, not a behaviour check.

**Latency.** Local Typesense, 300,000 synthetic conversations across 300 owners: p50 9 to 31 ms, p95 65 to 71 ms. Mean 3.8 searches per query, maximum 8.

## Limits

- **The cases are synthetic and small.** One author wrote the cases and the synonym list. The cases were committed first and the held-out split was not tuned on, but real questions will be less kind. Expect a smaller lift. **Measured since:** on 50 unseen cases this version finds 37.1%, not 83.1% ([follow-up](2026-12-23-recall-on-unseen-questions.md)).
- **Real overviews are longer** than these, so unrelated records will clear the coverage cutoff more often.
- **12 of 20 traps still return something.** Each shares a real word with the question.
- **Paraphrase misses remain**: about one in three, for example "how much to fix my car" when the summary says only "Honda". A word list cannot close this. Vectors can.
- **Cross-language search does not work**, and one such case got worse (a Spanish question about an English record). Names said only in a transcript need `search_transcripts`.
- **No vector baseline.** The eval cannot run Pinecone, so it does not show that keyword search matches it.

## Pinecone PR 2

The vector path is already off, so PR 2 changes no result today. What it removes is the way back. That is still worth keeping while the paraphrase gap is open and no live number exists. New conversations have had no vectors since the switch went off, so the way back loses value daily and this should not stay open for long.

**Go when all three hold:**

1. This change has served for 7 days with the switch on and has not been rolled back.
2. Over those 7 days, negative chat ratings per rated reply are no higher than the 7 days before.
3. The SCA-8262 recall review is closed.

Deleting the indexes or the account cannot be undone. It is a separate decision for SCA-8262, and this report does not support it.

## Before and after release

- **Hosted MCP on Go would undo this.** `backend-go` has its own MCP search with the old newest-first sort, and with Pinecone off its router keeps `search_conversations` and `search_memories` in Go. That wave is at weight zero. Before it moves, forward those two tools to Python or port the ranking. The generated Go registry already carries the new descriptions.
- **Empty keyword results will rise.** `omi_chat_search_tool_outcomes_total{path="keyword",outcome="empty"}` goes up by design. Judge the change on ratings, not on that counter.
- **Other callers get the new ranking too**: Dream search, app integrations and default memory search share these functions.
- **Rollback:** `OMI_LEXICAL_RECALL_ENABLED=false`.

## Reproduce

From `backend/`, in about 3 seconds, offline:

```bash
python -m testing.evals.mcp_chat_search_eval --failures
```

Add `--typesense-url http://127.0.0.1:8108` to use an empty local Typesense server. The simulator and the real server agree on 149 of 150 outcomes with the switch off and 147 of 150 with it on.
