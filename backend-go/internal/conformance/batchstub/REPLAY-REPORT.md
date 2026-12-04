# Go session-log replay parity

The final-state gate compares published transcript text, projected speech
seconds and paid vendor submissions by route per upload. It also compares
conversation capture membership and the same metrics per conversation.
`GB-SPLIT` explains a connected regrouping only if its changed boundaries
fall at capture-clock gaps and concatenating its transcripts in capture order
preserves text, speech and paid-call totals. The upload metrics must also agree.
Conversation document IDs are implementation-local.

The Go driver exercises production session intake, SQL reservation and
settlement, and the debounced Firestore writer. Each pinned preparation unit
becomes one Go chunk, matching the serving intake boundary. The recorder reads
the published documents from the emulator and the settled speech from Postgres.
The Python reference snapshots its persisted assignment rows and projection
results. Both sides use pinned PCM and recognition timelines, with no live
provider calls. Local GPU authorization is tracked as compute, outside paid
vendor-call parity.

Run from `backend-go` with JDK 21 and `TEST_FIRESTORE_REQUIRED=1`:

```sh
REPLAY_REPORT=/path/to/fresh/report-dir ./cmd/batchreplayd/local.sh --final --tier S
REPLAY_REPORT=/path/to/another/report-dir ./cmd/batchreplayd/local.sh --final --tier C
```

The prior edit-level baseline is in `4a78b279aef`. The edit-level runner
remains available through the default `local.sh --tier S|C` invocation.

## Results

Paired run on 2026-12-04 at `604de3364103285ef74bfae3cdd014b9565532b8`,
with SL-CORE merged through `8238dc4924e`. Python final-state A/A reported
zero differences for all 12 S cases and all 30 runnable C cases.

| Tier | Corpus | Compared | Strict passes | Insufficient | Upload text | Upload speech | Upload paid | Conversation text | Conversation speech | Conversation paid | Grouping | Strict total | GB-SPLIT |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 12 | 12 | 9 | 0 | 4 | 4 | 1 | 3 | 3 | 1 | 2 | 18 | 0 |
| C | 52 | 30 | 22 | 22 | 8 | 7 | 1 | 7 | 6 | 1 | 6 | 36 | 0 |

Seven formerly insufficient C cases completed the paired run.
`c-b02-retry-before-commit`, `c-b02-retry-after-commit`,
`c-b09-pull-takeover`, `c-b10-expired-token-after-takeover` and
`c-b14-crash-before-paid-start` passed final-state parity.
`c-b12-crash-and-retry-cap` and `c-b23-tombstone-scoped-to-conversation`
produced strict differences. The Go fixture advances the relevant SQL
reservations across virtual lease expiry and then lets Postgres evaluate the
reservation fence. The before-admission crash leaves Go before persistence.
These scenarios qualify the final state at the replay boundaries.

## Firestore and SQL operations

Go counts document reads and writes through the emulator proxy and top-level
Postgres statements through `pg_stat_statements`. Python counts logical
Firestore document operations in the simulator and has no SQL path in this
run. Figures cover only paired cases and exclude fixture seeding and final
observations. They include product calls made by the replay's scripted claim
and publication passes. The input denominator is the same pinned preparation
units on both sides, including silent and refused units with valid geometry.

| Tier | Input units | Go reads/unit | Go writes/unit | Go SQL/unit | Python reads/unit | Python writes/unit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 18 | 1.56 | 0.78 | 27.17 | 67.89 | 17.94 |
| C | 47 | 2.17 | 1.06 | 35.81 | 71.49 | 19.47 |

| Tier | Go complete chunks | Go reads / complete chunk | Go writes / complete chunk | Go SQL / complete chunk | Python committed units | Python reads / committed unit | Python writes / committed unit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 10 | 2.80 | 1.40 | 48.90 | 15 | 81.47 | 21.53 |
| C | 37 | 2.76 | 1.35 | 45.49 | 42 | 80.00 | 21.79 |

The S totals were 28 reads, 14 writes and 489 statements for Go, and 1,222
reads and 323 writes for Python. C totals were 102 reads, 50 writes and
1,683 statements for Go, and 3,360 reads and 915 writes for Python. The Go
writer used its ordinary fenced transaction path on this merged ref.

## Expected BYOK differences

`s11-own-key` and `c-b07-unknown-language-and-byok` exercise Python-owned
custom speech keys. Go refuses their signed admission before staging audio.
Their strict transcript, speech, paid-call and grouping findings remain in
the raw replay totals and are expected under the cohort rule.

## Residual differences by case

Each count is one failed final-state field at the indicated scope. Cases
without a difference are omitted. No grouping difference met GB-SPLIT.

| Tier | Case | Upload differences | Conversation differences |
| --- | --- | --- | --- |
| S | `s05-retryable-provider` | text, speech | text, speech |
| S | `s08-grant-releases-hold` | text ×2, speech ×2 | text, speech, grouping |
| S | `s11-own-key` | text, speech, paid | text, speech, paid, grouping |
| C | `c-b07-unknown-language-and-byok` | text, speech, paid | text, speech, paid, grouping |
| C | `c-b08-expired-hold-and-rollover` | text, speech | text, speech, grouping |
| C | `c-b08-grant-and-stale-funding` | text ×2, speech ×2 | text, speech, grouping |
| C | `c-b09-tenant-fairness` | text | text |
| C | `c-b12-crash-and-retry-cap` | text, speech | text, speech, grouping |
| C | `c-b12-retry-due` | text, speech | text, speech |
| C | `c-b13-empty-with-positive-vad` | — | grouping |
| C | `c-b23-tombstone-scoped-to-conversation` | text, speech | text, speech, grouping |

- The BYOK cases, `s11-own-key` and `c-b07-unknown-language-and-byok`, compare
  Python's paid vendor submission with the Go cohort refusal.
- `s08-grant-releases-hold`, `c-b08-expired-hold-and-rollover` and
  `c-b08-grant-and-stale-funding` compare Python's allowance release with
  Go admission refusal. No previously refused Go chunk is queued by the grant.
- `s05-retryable-provider` and `c-b12-retry-due` reach Python success after
  retry. Go records a failed completion after authorization. In
  `c-b12-crash-and-retry-cap`, Python reaches its configured attempt cap,
  while the SQL reservation replay produces a completed chunk.
- `c-b13-empty-with-positive-vad` retains a Go processing conversation with
  empty text and no vendor spend. Python's quarantine has no published row.
- In `c-b23-tombstone-scoped-to-conversation`, the two uploads share a Go
  session. Deleting that document prevents its flush, while Python's
  separate target for the sibling still publishes. The per-upload settlement
  also differs.
- `c-b09-tenant-fairness` has a strict transcript digest difference with
  equal capture membership, speech and paid totals.

## Insufficient C cases

Each case stopped before paired comparison at the first unsupported
boundary below.

- `c-b01-replaced-object-and-foreign-ref` — no object simulator hook at replace_generation.
- `c-b01-retention-deadlines` — no retention driver action.
- `c-b03-missing-swapped-siblings` — no pause hook at before_admission_commit.
- `c-b05-open-tail-seal-and-replay` — record admission has no simulator entry point.
- `c-b05-stale-seal-and-claim-timeout` — record admission has no simulator entry point.
- `c-b06-source-reuse-equivalent` — equivalent source reuse needs authenticated source markers and an alias receipt.
- `c-b15-hold-with-no-eligible-provider` — no redrive simulator hook at provider.
- `c-b15-rotate-provider-intent` — no pause hook at before_provider_settle.
- `c-b16-record-barrier-dead-letter` — record admission has no simulator entry point.
- `c-b16-revoked-dead-letter` — no redrive simulator hook at gpu.
- `c-b18-part-claim-rotation` — no crash simulator hook at after_projection_part.
- `c-b19-invalid-result-authentication-tag` — no result simulator hook at after_result_persist.
- `c-b19-retryable-read-failure` — no fault simulator hook at projection_result_read.
- `c-b20-usage-commit-with-silent-sibling` — no crash simulator hook at after_usage_commit.
- `c-b23-stale-generation-after-purge` — no pause hook at before_assignment.
- `c-b25-application-error-is-not-contention` — no fault simulator hook at merge_transaction.
- `c-b25-contention-recomputes-authority` — no pause hook at before_merge_commit.
- `c-b26-bounded-same-owner-shadow` — no shadow driver action.
- `c-b26-foreign-shadow-reader-refused` — no shadow driver action.
- `c-b27-eof-word-beyond-tolerance` — no result simulator hook at after_result_persist.
- `c-b29-wal-exact-bounds-receipt-replay` — wal_bundle admission has no simulator entry point.
- `c-b29-wal-over-bound-and-mutation` — wal_bundle admission has no simulator entry point.

## Verification

`go build ./...`, `go vet ./...`, and `go run ./tools/archcheck .` passed.
The race tests for `cmd/batchcompare`, `cmd/batchreplayd`,
`internal/batchcompare/...` and `internal/conformance/batchstub` passed with
private Postgres and Firestore emulator coverage required.
