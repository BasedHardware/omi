# Go batch replay parity

The replay compares the Go kernel on private Postgres and Firestore emulator against the Python simulator using the pinned synthetic corpus. Every rule is still proposed. The comparator runs in what-if mode.

Run from `backend-go` with JDK 21 and `TEST_FIRESTORE_REQUIRED=1`. Set `REPLAY_REPORT` to a fresh directory outside Git for each `./cmd/batchreplayd/local.sh --tier S|C` invocation.

## Differences by family

| Stage | Tier | Compared | Insufficient cases | Status | Order | Speech | Edit | Paid | Internal | Total | What-if explained |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| INT3 baseline | S | 10 | 2 | 37 | 42 | 12 | 327 | 12 | 106 | 536 | 0 |
| Emitter alignment | S | 11 | 1 | 49 | 28 | 14 | 162 | 1 | 63 | 317 | 0 |
| Port gaps | S | 12 | 0 | 17 | 13 | 6 | 514 | 1 | 26 | 577 | 0 |
| Contract coverage | S | 12 | 0 | 17 | 13 | 6 | 514 | 1 | 26 | 577 | 0 |
| Residual pass | S | 12 | 0 | 13 | 5 | 2 | 86 | 1 | 12 | 119 | 0 |
| INT3 baseline | C | 13 | 39 | 57 | 68 | 24 | 571 | 20 | 165 | 905 | 0 |
| Emitter alignment | C | 13 | 39 | 74 | 44 | 22 | 228 | 1 | 96 | 465 | 0 |
| Port gaps | C | 17 | 35 | 18 | 16 | 6 | 1256 | 1 | 35 | 1332 | 0 |
| Contract coverage | C | 23 | 29 | 34 | 16 | 6 | 1345 | 1 | 37 | 1439 | 0 |
| Residual pass | C | 23 | 29 | 21 | 5 | 2 | 222 | 1 | 12 | 263 | 0 |

The baseline is from `a1f18673443`. Emitter alignment ran from the PARITY worktree based on `2146a3a30cf`, which already includes INT2's cache-hit preparation reload. s02-repeat-upload is now comparable. Counts include only comparator differences. The comparator additionally reported 11 S and 18 C relational-clock findings for lease instants.

Go now records logical conversation patches from each newly committed assignment and emits the admission order key, stable poll checkpoint keys, and lease duration. Python's replay-only emitter now records local Parakeet GPU admission as `gpu_admit`; BYOK still emits paid STT. The remaining paid differences are s11-own-key and c-b07-unknown-language-and-byok. Their Go admissions refuse the BYOK route.

S01 parked after its first assignment because the next planner read decoded the transcript but left compressed `user_corrections` in the logical row. Writing that row back then tried to encode a string as a correction array. The adapter now decodes that protected field before planning. S01 projects all three units. The same fix enables c-b09-tenant-fairness, c-b17-bounded-head-wait, c-b17-strict-late-capture and c-b20-complete-all-siblings. The higher edit count includes the newly compared writes, plus index shifts in `fields_set` when the two patches differ.

The batch store now releases eligible allowance-held units into the queue in capture order and marks elapsed custody without dispatch. Release checks the current queue entitlement generation under lock. Replay drives the adapter directly. The serving entitlement reconciler still needs to call it. Both expiry fixtures now cross the current 59-day staged-input terminal window at day 60. Python uses an offline staging URI so it can exercise the existing expiry predicate. S02, S08 and S09 have checkpoint regressions alongside S01 in `TestSmokeReplayReachesCheckpoint`.

The contract script now drives explicit claims, renewal within a live lease, matching and altered completion replays, durable Python status polls, and invalid-duration admission with a separate untrusted-target upload. Six additional C cases compare. The heartbeat case exercises renew and complete on both sides. Exact database-clock instants remain outside that evidence. The foreign poll exposes Python 403 versus Go's owner-scoped not-found view. Go's synthetic owner purge erases queue rows and tracks erasure in memory, so it cannot qualify Firestore purge behavior.

Python A/A reports zero differences for 12 S and 23 C cases. The final paired run separately reports 19 S and 41 C relational-clock findings. Those findings concern absolute lease times and are outside the difference totals.

The residual pass compares patch field names by membership. Each omitted field still fails the strict edit gate. It also aligns PCM sample edges, assignment policy defaults and the upload sequence slots for completion and usage. Retry-due and lost-response cases now run through the lease and settlement paths. Reclaim uses the expiry observation's database clock, which prevents an earlier claim inspection from making a just-expired predecessor appear live. The replay advances only the affected queue rows. Positive-VAD empty recognition enters quarantine on both sides.

## Residual classes

- **Conversation patch membership.** Within matched edits, transcript digests, conversation identity and part order agree. The Go logical plan carries columns from already encoded conversation rows. The Python simulation uses a passthrough encoder and no-op processing-field invalidation. In S01, the additional names include home and summary materialization fields and the correction compression marker. Python retains `episode_id` and `client_processing` in captures where Go's writer drops or clears them. Treat the membership differences as strict until both emitters witness the same write boundary. A new evidence-normalization candidate could distinguish explicitly enumerated storage-only bookkeeping fields from logical edits after proving that user-visible content and publication agree.
- **BYOK admission and paid calls.** `s11-own-key` and `c-b07-unknown-language-and-byok` exercise the intentional initial cohort exclusion. Python accepts and records the would-pay vendor operation. Go refuses admission. The refusal causes the downstream edit, order, speech, completion and status differences. These cases remain strict gaps for a BYOK cohort and have no matching named exception.
- **Poll publication.** `c-b22-poll-through-publication` sees the Go view stay queued between accepted compute completion and projection. Python derives processing from the unit receipt immediately. This is a public status port gap.
- **Privacy and poll access.** `s10-owner-deleted-in-flight` and `c-b22-foreign-and-deleted-poll` differ in status and erasure evidence. Go's replay clears the queue and marks the owner erased in memory. Python performs its simulated purge and applies a distinct foreign-access response. The Go route's owner-scoped lookup can give 404 where Python returns 403. These cases still need end-to-end privacy and phone response parity evidence. GB-07's rescan exception does not qualify while strict status differs.
- **Positive-VAD empty recovery.** `c-b13-empty-with-positive-vad` produces the same held quarantine. Only Python emits the recovery-held decision. A new internal rule candidate would require proving equivalent retained custody, later recovery and payment behavior. The current case stops before recovery.
- **Declared rules.** GB-01 through GB-11, PB-01 and PB-02 remain proposed. None matched a residual difference in what-if mode. In particular, lost-response/expiry cases `s06-lost-provider-response` and `c-b14-lost-response-redelivered-twice` agree after the reclaim fix. They need no GB-02 exception. The GB-09 retry-duration candidate also explains zero differences.

### Compared cases with differences

| Tier | Case | Total | Status | Order | Speech | Edit | Paid | Internal |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | s01-three-units | 34 | 0 | 0 | 0 | 34 | 0 | 0 |
| S | s03-interleaved-owners | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| S | s04-out-of-order-compute | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| S | s08-grant-releases-hold | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| S | s10-owner-deleted-in-flight | 11 | 8 | 0 | 0 | 0 | 0 | 3 |
| S | s11-own-key | 23 | 5 | 5 | 2 | 1 | 1 | 9 |
| C | c-b06-source-reuse-range-changed | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| C | c-b07-supported-and-unsupported-language | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| C | c-b07-unknown-language-and-byok | 23 | 5 | 5 | 2 | 1 | 1 | 9 |
| C | c-b08-grant-and-stale-funding | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| C | c-b09-tenant-fairness | 34 | 0 | 0 | 0 | 34 | 0 | 0 |
| C | c-b13-empty-with-positive-vad | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| C | c-b17-bounded-head-wait | 34 | 0 | 0 | 0 | 34 | 0 | 0 |
| C | c-b17-strict-late-capture | 34 | 0 | 0 | 0 | 34 | 0 | 0 |
| C | c-b18-multipart-uninterrupted | 17 | 0 | 0 | 0 | 17 | 0 | 0 |
| C | c-b20-complete-all-siblings | 34 | 0 | 0 | 0 | 34 | 0 | 0 |
| C | c-b22-foreign-and-deleted-poll | 16 | 14 | 0 | 0 | 0 | 0 | 2 |
| C | c-b22-poll-through-publication | 2 | 2 | 0 | 0 | 0 | 0 | 0 |
| C | c-b27-eof-word-within-tolerance | 17 | 0 | 0 | 0 | 17 | 0 | 0 |

The remaining six S cases and ten C cases have zero differences.

## Coverage limits

The following pinned C cases could not complete a comparable run. Each reason names the first missing hook, input, or execution boundary.

- `c-b01-replaced-object-and-foreign-ref` — no object simulator hook at replace_generation
- `c-b01-retention-deadlines` — no retention driver action
- `c-b02-retry-after-commit` — no crash simulator hook at after_admission_commit
- `c-b02-retry-before-commit` — no crash simulator hook at before_admission_commit
- `c-b03-missing-swapped-siblings` — no pause hook at before_admission_commit
- `c-b05-open-tail-seal-and-replay` — record admission has no simulator entry point
- `c-b05-stale-seal-and-claim-timeout` — record admission has no simulator entry point
- `c-b06-source-reuse-equivalent` — equivalent source reuse needs authenticated source markers and an alias receipt
- `c-b09-pull-takeover` — no pause hook at after_pull_claim
- `c-b10-expired-token-after-takeover` — no fail driver action
- `c-b12-crash-and-retry-cap` — no crash simulator hook at after_lease
- `c-b14-crash-before-paid-start` — no crash simulator hook at before_provider_submit
- `c-b15-hold-with-no-eligible-provider` — no redrive simulator hook at provider
- `c-b15-rotate-provider-intent` — no pause hook at before_provider_settle
- `c-b16-record-barrier-dead-letter` — record admission has no simulator entry point
- `c-b16-revoked-dead-letter` — no redrive simulator hook at gpu
- `c-b18-part-claim-rotation` — no crash simulator hook at after_projection_part
- `c-b19-invalid-result-authentication-tag` — no result simulator hook at after_result_persist
- `c-b19-retryable-read-failure` — no fault simulator hook at projection_result_read
- `c-b20-usage-commit-with-silent-sibling` — no crash simulator hook at after_usage_commit
- `c-b23-stale-generation-after-purge` — no pause hook at before_assignment
- `c-b23-tombstone-scoped-to-conversation` — no delete_conversation privacy transition in the driver
- `c-b25-application-error-is-not-contention` — no fault simulator hook at merge_transaction
- `c-b25-contention-recomputes-authority` — no pause hook at before_merge_commit
- `c-b26-bounded-same-owner-shadow` — no shadow driver action
- `c-b26-foreign-shadow-reader-refused` — no shadow driver action
- `c-b27-eof-word-beyond-tolerance` — no result simulator hook at after_result_persist
- `c-b29-wal-exact-bounds-receipt-replay` — wal_bundle admission has no simulator entry point
- `c-b29-wal-over-bound-and-mutation` — wal_bundle admission has no simulator entry point


## Platform handoff

The replay-only settlement bridge still stands in for a transaction-scoped queue method with this signature.

```go
func (s *Store) SettleExternalTx(
    ctx context.Context, tx pgx.Tx, owner, jobKey string, token int64, outcome Outcome,
) error
```

It must validate the tenant barrier and current unexpired token and apply the queue's existing outcome interpreter on the supplied transaction. Yield keeps the batch attempt and refunds the scheduler claim. DoneThen enqueues same-owner successors atomically with the batch receipt. B09 and B10 exact-clock qualification still need a controllable replay clock or a relational schedule that actually reaches expiry.
