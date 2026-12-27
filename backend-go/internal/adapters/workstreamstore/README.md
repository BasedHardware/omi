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
The apidreplay workstream cases use Python's default Pinecone setting
(`OMI_PINECONE_ENABLED` unset). Enabling vector refresh would require the
Python association writer and its partition routing effects.
