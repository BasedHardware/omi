# listen: the listen edge stream family

`listend` sits between a `/v4/listen` client and the Python handler. A session is either
**passthrough** (bytes relayed both ways, never parsed) or **edge** (audio decoded and sent to
Python as LEP1 batches). The wire contract is
[`docs/contracts/listen-edge-v1.md`](../../../docs/contracts/listen-edge-v1.md).

This is a stream family (`internal/stream/<family>`): a long-lived socket session with no queue
job. It does no I/O, and its ports, when they arrive, take this package's `Session` token
instead of a queue capability (see `tools/archcheck/stream.go`).

| Package | Holds |
| --- | --- |
| `listen` | the rollout cohort; later the session, its ports and `Session` |
| [`soniox`](soniox/README.md) | offline Soniox wire and final-word replay with no provider or writer authority |
| [`lep`](lep/README.md) | the LEP1 codec and `edge_control` parsing |
| [`rules`](rules/README.md) | admission, flush, close and client-text decisions as pure functions |

| Rule | Test |
| --- | --- |
| `bucket(uid, "listend_edge_v1")` is SHA-256 of `salt:uid`, first 4 bytes big-endian, / 2^32 × 100: the backend's `config.policy.batch.cohort_bucket`, bit for bit on the golden values | `TestTheCohortBucketMatchesPythonBitForBit` |
| A user is in the cohort when the bucket is below the percent | `TestACohortAdmitsBelowThePercentOnly` |

The bucket lives here, not in `rules`, because SHA-256 is outside the rules allowlist; keeping
Python's existing hash beats widening that list.

`Relay` binds socket ports to one session and serializes client data,
coalescer deadlines, and Python's control frames. Each direction has a single
reader and at most one unconsumed message. The WebSocket adapter bounds each
write to two seconds. The `cmd/listend` tests exercise forwarding, batching,
the text barrier, refusal fallback, and drain against an HTTP/WebSocket peer.

## Batch-only session engine

`Batch.Run` owns one authenticated fresh or resumed mobile batch session. The
[producer and archive](../../adapters/listenbatch/README.md) bind the
recording and return verified audio receipts through the session's
single client writer. A matching seal releases the producer. The
phone requires a separate immutable receipt to release original bytes.

| Rule | Test |
| --- | --- |
| Original bytes, one-shot claim, VAD, sample cursor and text barriers stay ordered through close. | `TestBatchOriginalsAndControlsPrecedeDisconnect` |
| Long text claims pair with the next binary frame. | `TestBatchLongClaimPairsBeyondBinaryLimit` |
| Never release an unsealed tail or persist after fence refusal. | `TestBatchNeverReleasesAnUncommittedOrFencedTail` |
| Send receipts for stored audio even when a later step fails or the server closes, only after a fresh owner check passes, and keep an unsent one queued. | `TestBatchReceiptDelivery` |
| Keepalive, lease renewal and restart flush use the same session. | `TestBatchKeepaliveRenewAndRestart` |

`TestEdgeClaimOrderMatchesPython` replays the text effects recorded by
`ListenReceiver._handle_text` through the WebSocket relay. If a barrier is
invalid JSON to Go, Python receives both the pending claim and the barrier
in order and decides which claim applies. This also covers Python's
non-finite numbers. Regenerate from `backend-go` with
`../backend/.venv/bin/python cmd/listend/testdata/claims.py`.
