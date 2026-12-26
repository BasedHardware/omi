# Keyword recall in one search

Follow-up to [recall on unseen questions](2026-12-23-recall-on-unseen-questions.md) (#30088).

**Verdict**

- **One search finds as much as five.** Same or better recall on both case sets, and better in a large account.
- **It costs the index less than the plain keyword search** that `OMI_LEXICAL_RECALL_ENABLED=false` runs, and does not hold up index writes at the load that made the five searches lose all of them.
- **Not measured: production.** These are synthetic records on a laptop. Compare the columns, not the milliseconds.

## What went wrong

Ranked recall sent up to five searches per question. Each scored text with typos allowed and words dropped until 30 or more records matched, across every account's vocabulary. A search holds up index writes while it runs. Typesense keeps working on a search for 30 s by default, and the SDK sends a timed-out one three more times, so once the node fell behind, the retries kept it there.

The first two reports measured latency one caller at a time and without writes. That test cannot show this.

## What changed

| | Before | Now |
|---|---|---|
| Searches per question | up to 5 | 1, plus 1 with typos allowed when nothing matches as spelled |
| How words are matched | scored text, typos, dropped words | filter on exact spellings of each word and its equivalents |
| Order of the 100 candidates | text score | records holding every word first, then newest |
| Server-side limit | 30 s | 2 s (4 s for the plain search) |
| Attempts | 4 | 1 |

A search the index cut short counts as an outage, not as an answer. Ranking, thresholds and word lists did not change.

## Recall

Real Typesense 29.0, `mcp_chat_search_eval`; 27.1 gives the same numbers.

| | Original 150: before | now | Unseen 50: before | now |
|---|---|---|---|---|
| All cases passed | 118 | 120 | 30 | 32 |
| recall@5 | 110/130 (84.6%) | 112/130 (86.2%) | 18/35 (51.4%) | 19/35 (54.3%) |
| Traps: nothing returned | 40% | 40% | 80% | 86.7% |

The unseen set has now been used to choose between query shapes, so read its gain as "no loss".

**In a large account.** The cases above search about 100 records. With the same records placed in an account of about 4,000, conversation cases only, recall@5 went from 69 to 71 of 105 (original) and from 9 to 13 of 32 (unseen). Taking only the 30 newest matches instead of 100 dropped it to 41 to 47 and 4 to 7: the size of the candidate pool matters more than the query.

**Misspelled words.** With one word misspelled in every question, recall@5 is 82/130 before; 75/130 without the typo search and 83/130 with it (measured on a prefix version of the same filter).

## Load

Typesense 29 limited to 2 CPUs, production schema, about 670,000 distinct words, records of 20 to 700 words, 20 index writes per second, 30 s per run, callers that do not wait for each other, 5 s client timeout. "Plain" is the search with the switch off, given only the keywords or the whole question. Worst of three runs, except where noted.

| Records | Searches/s | Query | Search p95 | Write p95 | Writes timed out |
|---|---|---|---|---|---|
| 300,000 | 10 | five searches | 187 ms | 516 ms | 0 |
| 300,000 | 10 | plain, keywords | 95 ms | 59 ms | 0 |
| 300,000 | 10 | plain, whole question | 24 s | 5 s | 1,540 of 1,869 (all runs) |
| 300,000 | 10 | **one search** | **28 ms** | **21 ms** | **0** |
| 300,000 | 40 | five searches | 39.9 s | 21 s | 1,849 of 1,849 (all runs) |
| 300,000 | 40 | plain, keywords | 243 ms | 2.1 s | 0 |
| 300,000 | 40 | **one search** | **47 ms** | **408 ms** | **0 of 1,849** |
| 1,200,000 | 10 | **one search** | **190 ms** | **1.6 s** | **0** |
| 1,200,000 | 40 | **one search** | **269 ms** | **5 s** | **490 of 1,849 (all runs)** |

The last row is the limit: at that load writes are on the edge of 5 s. A later pair of runs, alternating the two, lost 0 of 1,239 writes with one search and 1,132 with plain keywords.

Engine time per question at 1,200,000 records, one caller: mean 35 ms for one search, 47 ms for plain with keywords, 121 ms for five searches.

## Tried and dropped

- **Prefixes instead of listed spellings** (`price*`): same recall, 1.7 times the engine time.
- **Two searches**, all words plus any word: no better recall than one that sorts all-word matches first.
- **All words only, dropping words until something matches**: unseen recall@5 falls to 11 to 14 of 35.

## Reproduce

From `backend/`, with a local throwaway Typesense for each:

```bash
python -m testing.evals.mcp_chat_search_eval --typesense-url http://127.0.0.1:8108 [--blind]
python -m testing.evals.mcp_chat_search_load --typesense-url http://127.0.0.1:8109 --searches 40
```
