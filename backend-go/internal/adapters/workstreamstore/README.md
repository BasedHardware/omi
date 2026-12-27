# Workstream Firestore adapter

| Rule | Test |
| --- | --- |
| A focus session round trips within its UTC date, deletion returns missing on replay, and the account deletion marker prevents creation. | `TestFocusSessionLifecycle` |
| Dismissal updates only the authenticated owner's ledger row, including on replay. | `TestAttentionDismissIsOwnerScopedAndReplayable` |
| Concurrent event keys advance the sequence once each. A key replay with different content or generation is refused. | `TestJournalReplayAndConcurrentSequence` |
| Artifact receipts return the original result after review, and checkpoint receipts preserve monotonic progress. | `TestCheckpointAndArtifactReceipts` |
| PATCH replays the original receipt after a later update and refuses changed replay content. | `TestWorkstreamPatchReplaysOriginalSnapshot` |

Workstream detail reads the parent, linked tasks, journal, artifacts and
checkpoints in one deletion-fenced snapshot. The journal starts after
`max(0, latest_event_sequence - 100)`. Task visibility follows the Python
workstream reader's deletion and pre-pairing checks. Work intents commit
the source link, initial event and generation-scoped receipt atomically.
The default keeps Pinecone disabled. `TestWorkIntentIndexPython` also
exercises the gateway and Pinecone clients against loopback, including
partition routing, copying, rejection, uncertain settlement and 503 retries.
The recorder uses the real SDK with a byte upper bound for token counts on
short inputs. The operation UUID uses the recorder's seeded sequence.
`TestWorkIntentReplayAfterIndexFailure` checks that Go skips provider calls
on receipt replay. Python refreshes again even on replay. In the enabled
retry case, `then` records both calls and the partition write. Its
`expect_go` comes from the disabled retry, whose HTTP and Redis results
are identical. The test separately checks the difference in call counts.

Firestore reads per replay (Go / Python) are 15 / 15 for a task or a
refused upsert, 16 / 16 for a goal, 8 / 10 for gateway failure and
4 / 13 for the enabled retry. The gateway has separate retry budgets
for connections and 502, 503 and 504 responses (`TestEmbeddingRetryBudgets`).

Keep the index unwired in apid. This slice covers fresh open streams in
gateway mode using the committed projection. Python rehydrates the stream
and control after commit. Non-open streams, direct embeddings, token
truncation above the short-input bound and opt-in new-owner probes need
separate proof. Before rollout, supply authenticated clients, the resolved
data-plane host and index name, and verify deletion gates and partition
journal access. See the stagedtasks README for recording commands.
