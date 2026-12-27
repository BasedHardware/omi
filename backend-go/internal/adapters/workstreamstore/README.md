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
A fresh intent or workstream acceptance rehydrates the workstream before
the first provider call. The generation stays pinned to the transaction.
Python also reloads workflow control, so a concurrent generation reset
remains outside this comparison. Closed, absent and invalid projections
require two owner-checked fetches before deleting both copies. An empty
shared-namespace probe can initialize a new owner's partition. Existing
routes win, including registrations made during the probe.

`TestWorkIntentIndexPython` compares loopback calls and partition journal
state. `TestWorkIntentReplayAfterIndexFailure` checks that Go skips calls
on receipt replay. Python refreshes again. The enabled retry case records
both calls and the partition write in `then`. Its `expect_go` comes from the
disabled retry, whose HTTP and Redis results are identical.
Firestore reads (Go / Python) are 15 / 15 for an open task or refused
upsert, 16 / 16 for a goal, 11 / 11 for closure, 19 / 19 for first placement,
9 / 10 for embedding failure and 4 / 13 for the enabled retry.

The gateway searches Unicode prefixes up to 8191 cl100k tokens and retries
502, 503 and 504 twice. Query connection failures are terminal. Direct
OpenAI requests use 8191-token chunks and normalize the weighted average
when several chunks are needed. `TestEmbeddingRetryBudgets` and
`TestEmbeddingRetryAfter` pin retry behavior. `TestCl100kVocabulary`
reconstructs every mergeable rank and checks tiktoken's pinned SHA-256.
The Go dependency embeds the vocabulary. To seed Python offline from
`backend-go` before running the stagedtasks recording commands, use

```bash
export TIKTOKEN_CACHE_DIR=$(mktemp -d)
cat >"$TIKTOKEN_CACHE_DIR/ranks.go" <<'GO'
package main
import ("encoding/base64"; "fmt"; "github.com/tiktoken-go/tokenizer/codec")
func main() {
    enc := codec.NewCl100kBase()
    for rank := range uint(100256) {
        b, err := enc.Decode([]uint{rank})
        if err != nil { panic(err) }
        fmt.Printf("%s %d\n", base64.StdEncoding.EncodeToString([]byte(b)), rank)
    }
}
GO
go run "$TIKTOKEN_CACHE_DIR/ranks.go" > "$TIKTOKEN_CACHE_DIR/9b5ad71b2ce5302211f9c61530b329a4922fc6a4"
```

Keep the units undeployed. Select `OMI_PINECONE_ENABLED=false` explicitly
to skip indexing. Enabling it requires a Firestore emulator,
`PINECONE_INDEX_NAME`, an HTTP loopback `OMI_LLM_GATEWAY_URL` with a port,
and a synthetic `OMI_LLM_GATEWAY_SERVICE_TOKEN`. The local stub must serve
both embeddings formats and the index API at this origin. Set
`OMI_LLM_GATEWAY_FEATURE_MODE=gateway` for text input and direct fallback.
Live selection remains blocked until the gateway supports partition
operations and token input. Keep provider credentials in the gateway.
Verify Firestore partition route and
operation writes, deletion gate reads and Pinecone stats, query, fetch,
upsert and delete grants. Preserve the existing new-owner controls
`PINECONE_NEW_OWNER_PARTITION_FAMILIES` and `PINECONE_NEW_OWNER_CUTOFF_ISO`.
