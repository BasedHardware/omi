# Finding what one large account saved

`python -m testing.evals.mcp_chat_search_eval --account` asks one invented account for 150 facts it holds, in English, Spanish and Japanese, 460 questions in all. `tests/unit/test_recall_account.py` runs the same in CI.

The account holds 1,075 memories, 1,063 open and 92 finished tasks, and 105 conversations. The real index writers and the real tools run; only the Firestore client and the search engine are replaced. An answer is scored from the text the model reads:

- **found**: the answer is in it.
- **not found**: it is not, and nothing says that part of the account was not searched. This is the bad outcome.
- **couldn't look**: it is not, and the tool says so.

| Asked for | Before: found | not found | couldn't look | After: found | not found | couldn't look |
|---|---|---|---|---|---|---|
| **all, index up** | 57 | 152 | 21 | 194 | 0 | 36 |
| **all, index down** | 28 | 181 | 21 | 136 | 0 | 94 |
| memories in the newest 100 | 1 | 24 | 0 | 25 | 0 | 0 |
| older memories, MCP | 0 | 35 | 0 | 35 | 0 | 0 |
| older memories, chat | 0 | 35 | 0 | 35 | 0 | 0 |
| memories only the index reaches | 5 | 5 | 0 | 10 | 0 | 0 |
| memories nothing reaches | 0 | 5 | 0 | 0 | 0 | 5 |
| open tasks in the newest 100 | 4 | 1 | 0 | 4 | 0 | 1 |
| older open tasks | 0 | 18 | 0 | 14 | 0 | 4 |
| open tasks past the newest 1,000 | 0 | 3 | 0 | 0 | 0 | 3 |
| finished tasks | 2 | 2 | 0 | 2 | 0 | 2 |
| conversations by title, chat | 12 | 12 | 0 | 24 | 0 | 0 |
| conversations by title, desktop | 12 | 12 | 0 | 24 | 0 | 0 |
| spoken only, transcript search | 21 | 0 | 0 | 21 | 0 | 0 |
| spoken only, ordinary search | 0 | 0 | 21 | 0 | 0 | 21 |

Rows below the first two are with the index up. "Before" is `cedd82a54d`.

## What it shows and what it does not

- **Japanese tasks are still not found** unless they are typed word for word. Task search splits on spaces. They count as "couldn't look" only because this account has more than 1,000 open tasks; on a smaller one they would be "not found".
- Speech is found only when the model uses the transcript search with words that were said.
- The memories that only the index reaches are placed there by the test. An account whose index deliveries have not run has fewer.
- The search engine is the simulator in `typesense_sim.py`, not Typesense. Real Typesense may split Japanese differently, so treat the Japanese conversation rows as a regression check, not a measurement.
- The facts and the questions were written by the same author. The totals show regressions; they do not predict production recall.
