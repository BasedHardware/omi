# Workstream Firestore adapter

| Rule | Test |
| --- | --- |
| A focus session round trips within its UTC date, deletion returns missing on replay, and the account deletion marker prevents creation. | `TestFocusSessionLifecycle` |
| An attention item has no title while its conversation names a line that was deleted beside it. | `TestAttentionTitleOfAConversationThatNamesDeletedLines` |
| Dismissal updates only the authenticated owner's ledger row, including on replay. | `TestAttentionDismissIsOwnerScopedAndReplayable` |
| Concurrent event keys advance the sequence once each. A key replay with different content or generation is refused. | `TestJournalReplayAndConcurrentSequence` |
| Artifact receipts return the original result after review, and checkpoint receipts preserve monotonic progress. | `TestCheckpointAndArtifactReceipts` |
| PATCH replays the original receipt after a later update and refuses changed replay content. | `TestWorkstreamPatchReplaysOriginalSnapshot` |

Workstream detail reads the parent, linked tasks, journal, artifacts and
checkpoints in one deletion-fenced snapshot. The journal starts after
`max(0, latest_event_sequence - 100)`. Task visibility follows the Python
workstream reader's deletion and pre-pairing checks. Work intents commit
the source link, initial event and generation-scoped receipt atomically.

## Before traffic

Go implements work intents and workstream acceptance with the association
index off. Python defaults to off and can refresh the vector index when
enabled. Go has no vector writer. Startup requires an explicit false value
for `OMI_PINECONE_ENABLED` when selecting `work-intents` or `candidate-accept`.
Keep these routes out of traffic until the target configuration is verified
off. If indexing is required, support for the Python writer and its partition
routing is a blocker.
