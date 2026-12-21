# Live transcript replay

Only the offline Soniox differential calls this adapter. It requires a local
Firestore emulator, a demo project, and a current typed replay policy at
zero. No handler, provider credential, live traffic or rollout is connected.

## Authority and limits

The shared Python recording-session document binds owner, recording and
conversation. Bind atomically installs the marker and a 300-second recovery
lease or renews a matching lease. It confers **no exclusive live producer
authority**. Every append reads the current documents in a fenced transaction.
It never creates a conversation or takes a batch token. A cross-runtime
producer fence is still required before serving live traffic.

The supported row is an in-progress, enhanced, inline transcript with the
replay fixture's closed field set. The single connection has one Soniox
epoch, one contiguous acknowledged PCM16 run at 16 kHz and one plain word
per callback. The receiver keeps only the current proven tail. A restart
loses that proof. The row stores the speaker scope, encrypted segments and
the last two encrypted absorption commits. The timeline origin is immutable.
Unsupported encrypted formats, manual edits, identity inference, sync,
batch, shared, projected and recovery state fail closed. A 256 KiB
uncompressed bound keeps replay below the inline document budget.

Bind and append each read at most seven documents per attempt, including
the deletion marker, profile, generation, legal gate, conversation tombstone,
session and conversation. Bind writes at most two documents. A new word
updates one. A duplicate does neither a write nor a send. Neither transition
changes a watched lifecycle field. No Redis writer or production read is added.
The differential compares the recording session, conversation and socket frames.
It checks Home version changes on the conversation. Python's separate
`episode_links` dirty and control writes are outside this emulator adapter.
Serving would also require those Home feed receipts.

| Rule | Test |
| --- | --- |
| Only local demo stores and current zero policy | TestLiveEmulatorOnly, TestLivePolicyAndLease |
| Recovery lease, phase, deletion, privacy, ownership, schema and encryption fences | TestLiveTransactionFences |
| Ordered accepted audio, no recovered proof, duplicate after lost reply | TestLiveProofAndRetry |
| A lost commit acknowledgement cannot bridge another speaker | TestLiveAmbiguousCommitCannotProveBehindTail |
| Cross-owner envelope rejection | TestLiveProtectedJSON |
| Python binding, Redis epoch, decrypted state, Home version, receipt and actual client text frames | TestSonioxPythonDurableReplay |

Run the [Soniox test command](../../stream/listen/soniox/README.md) with
`-run 'Test(Live|Soniox)'` and include `./internal/adapters/listenlive` and
`./internal/platform/crypt`. Use only isolated emulators and synthetic keys.
