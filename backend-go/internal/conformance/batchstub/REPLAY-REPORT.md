# Go session-log replay parity

The final-state gate compares published transcript text, projected speech
seconds and paid vendor submissions by route per upload. It also compares
capture membership and the same metrics per conversation. `GB-SPLIT` permits
regrouping at capture-clock gaps when text in capture order, speech and paid
calls agree at both scopes. Conversation document IDs are local to each engine.

Go stages pinned synthetic PCM and drives production session intake, SQL
reservation and settlement, and the Firestore writer. It observes the quiet
transcript in the emulator and settled speech in Postgres. Python snapshots
persisted model assignment and projection output in its local simulator. Both
sides use pinned recognition timelines. Local GPU authorization counts as
compute. The paid-call metric counts vendor requests.

Run from `backend-go` with JDK 21 and `TEST_FIRESTORE_REQUIRED=1`:

```sh
REPLAY_REPORT=/path/to/fresh/report-dir ./cmd/batchreplayd/local.sh --tier S
REPLAY_REPORT=/path/to/another/report-dir ./cmd/batchreplayd/local.sh --tier C
```

## Final results

Local replay on 2026-12-04 measured the serving code at `1920db620a4b6e689c14a69205c25d8afc79db5c`.

| Tier | Corpus | Compared | Strict passes | Expected BYOK cases | Insufficient | Strict fields | GB-SPLIT |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 12 | 12 | 11 | 1 | 0 | 7 | 0 |
| C | 52 | 33 | 32 | 1 | 19 | 7 | 0 |

Go final-state A/A had zero differences over 12 S cases. Python final-state
A/A had zero differences over 33 runnable C cases.

Every remaining strict difference comes from `s11-own-key` or
`c-b07-unknown-language-and-byok`. Python serves BYOK owners. Go's signed
admission refuses them before staging audio. Each case has three differing
upload metrics, three differing conversation metrics and one grouping
difference. The raw gate retains these expected findings.

The fairness mismatch was in Go. The rebuild was applying live-text replacement
to already placed speech from a different batch chunk. Overlapping chunks can
now both contribute text and edits still remap within the applicable source.
`c-b09-tenant-fairness` agrees on both upload and conversation text.

The retry and attempt-cap cases use SQL attempts and due times. A definitive
GPU failure can retry under a new token. Ambiguous paid vendor responses and
expired authorized leases retain the one-shot spend fence. Allowance replay
drives the queue's monotonic entitlement observations and verifies grant release,
stale observations and custody expiry. The serving integration still needs a
production entitlement feed into that API. The empty positive-VAD case discards
the generated processing row. The worker HTTP completion validates the measured
speech receipt and settles `no_recoverable_speech` without contributing speech
usage or leaving a live reservation. The scoped-delete case seeds explicit targets
and drives the Go privacy purge, so the sibling remains eligible to publish.

Three formerly insufficient C cases now compare cleanly:

- `c-b19-retryable-read-failure` injects a failed Python result read and a
  failed Go publication pass, then checks recovery from retained state.
- `c-b20-usage-commit-with-silent-sibling` redelivers after the usage commit
  and checks the quiet upload containing speech and a silent sibling.
- `c-b25-application-error-is-not-contention` checks a Python application
  error escaping the merge transaction and a failed Go publication attempt
  before the next pass.

## Firestore and SQL work per prepared unit

The tables use paired cases and the same prepared input denominator on both
sides, including silent and refused units with valid geometry. The Go proxy
excludes setup and final observations. Python counts logical operations in the
in-process reference, including scripted checkpoints. Deletes are shown
separately from writes. Go uses ordinary fenced publication transactions.

| Tier | Input units | Go reads | Go writes | Go deletes | Go SQL statements | Python reads | Python writes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 18 | 1.89 | 0.94 | 0.00 | 33.56 | 76.56 | 17.94 |
| C | 53 | 2.42 | 1.17 | 0.04 | 39.21 | 81.00 | 19.25 |

| Tier | Go complete chunks | Go reads / complete chunk | Go writes / complete chunk | Python committed units | Python reads / committed unit | Python writes / committed unit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S | 13 | 2.62 | 1.31 | 15 | 91.87 | 21.53 |
| C | 44 | 2.91 | 1.41 | 48 | 89.44 | 21.25 |

The S run counted 34 reads, 17 writes and 604 SQL statements in Go, and
1,378 reads and 323 writes in Python. C counted 128 reads, 62 writes, 2
deletes and 2,078 statements in Go, and 4,293 reads and 1,020 writes in Python.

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
- `c-b23-stale-generation-after-purge` — no pause hook at before_assignment.
- `c-b25-contention-recomputes-authority` — no pause hook at before_merge_commit.
- `c-b26-bounded-same-owner-shadow` — no shadow driver action.
- `c-b26-foreign-shadow-reader-refused` — no shadow driver action.
- `c-b27-eof-word-beyond-tolerance` — no result simulator hook at after_result_persist.
- `c-b29-wal-exact-bounds-receipt-replay` — wal_bundle admission has no simulator entry point.
- `c-b29-wal-over-bound-and-mutation` — wal_bundle admission has no simulator entry point.

## Legacy Go kernel removal

The cleanup removed 140 files and 26,985 lines, with 420 added lines for a net
reduction of 26,565. This includes 17,691 removed Go implementation lines,
6,779 Go test lines, 263 SQL migration lines and 2,252 fixture, script and
documentation lines.

| Area | Lines removed |
| --- | ---: |
| Ordered commit, intake, reuse, projection and other retired domain code in `internal/batch` | 9,834 |
| Retired SQL store and migrations in `internal/adapters/batchstore` | 4,991 |
| Ledger bridge in `internal/adapters/batchledger` | 2,299 |
| Projection shell and part receipts in `internal/adapters/batchconv` | 4,146 |
| Follow-up adapters in `internal/adapters/batchfollow` | 2,149 |
| Artifact and erase journal adapters, command, endpoints and runbook | 1,659 |
| Old replay kernel and retired conformance fixture paths | 1,907 |

<details>
<summary>Deleted paths and line counts</summary>

```text
   94  backend-go/cmd/batcherasereplay/journal.go
  108  backend-go/cmd/batcherasereplay/main.go
  210  backend-go/cmd/batcherasereplay/replay_test.go
  247  backend-go/cmd/batchreplayd/kernel.go
   57  backend-go/cmd/batchreplayd/kernel_allowance.go
   54  backend-go/cmd/batchreplayd/kernel_faults.go
   50  backend-go/cmd/batchreplayd/kernel_queue.go
  319  backend-go/cmd/batchreplayd/kernel_records.go
  331  backend-go/cmd/batchreplayd/kernel_run.go
  145  backend-go/cmd/batchreplayd/kernel_scripted.go
  201  backend-go/cmd/batchreplayd/kernel_test.go
   69  backend-go/cmd/batchreplayd/parity_test.go
  128  backend-go/cmd/workerd/batch_erase.go
  251  backend-go/cmd/workerd/batch_reuse_test.go
  147  backend-go/cmd/workerd/batch_source_reuse_test.go
   74  backend-go/docs/batch-restore-erasure.md
   87  backend-go/internal/adapters/batchconv/assign.go
  117  backend-go/internal/adapters/batchconv/corrections.go
  311  backend-go/internal/adapters/batchconv/discovery.go
   25  backend-go/internal/adapters/batchconv/discovery_test.go
   55  backend-go/internal/adapters/batchconv/material_test.go
  149  backend-go/internal/adapters/batchconv/plan.go
  100  backend-go/internal/adapters/batchconv/points.go
  209  backend-go/internal/adapters/batchconv/reader.go
  141  backend-go/internal/adapters/batchconv/receipt.go
  486  backend-go/internal/adapters/batchconv/store_test.go
  168  backend-go/internal/adapters/batchconv/testdata/generate.py
 1616  backend-go/internal/adapters/batchconv/testdata/python_rows.json
  170  backend-go/internal/adapters/batchconv/write.go
  191  backend-go/internal/adapters/batchfollow/assignment.go
  146  backend-go/internal/adapters/batchfollow/chunks.go
  155  backend-go/internal/adapters/batchfollow/coordination.go
  428  backend-go/internal/adapters/batchfollow/followup_test.go
  150  backend-go/internal/adapters/batchfollow/objects.go
   70  backend-go/internal/adapters/batchfollow/objects_test.go
  352  backend-go/internal/adapters/batchfollow/playback.go
   94  backend-go/internal/adapters/batchfollow/range_audio.go
  106  backend-go/internal/adapters/batchfollow/receipt.go
   57  backend-go/internal/adapters/batchledger/README.md
  202  backend-go/internal/adapters/batchledger/admission.go
  152  backend-go/internal/adapters/batchledger/authority.go
  195  backend-go/internal/adapters/batchledger/completion.go
   63  backend-go/internal/adapters/batchledger/effect.go
   94  backend-go/internal/adapters/batchledger/erase.go
   88  backend-go/internal/adapters/batchledger/handback.go
  152  backend-go/internal/adapters/batchledger/ingress.go
  175  backend-go/internal/adapters/batchledger/ledger.go
  302  backend-go/internal/adapters/batchledger/ledger_test.go
  111  backend-go/internal/adapters/batchledger/legacy_effect.go
   61  backend-go/internal/adapters/batchledger/privacy_write.go
   32  backend-go/internal/adapters/batchledger/privacy_write_test.go
  270  backend-go/internal/adapters/batchledger/race_test.go
   81  backend-go/internal/adapters/batchledger/status.go
   45  backend-go/internal/adapters/batchledger/status_test.go
  176  backend-go/internal/adapters/batchledger/usage.go
   43  backend-go/internal/adapters/batchledger/usage_test.go
   69  backend-go/internal/adapters/batchobjects/authority.go
   58  backend-go/internal/adapters/batchobjects/authority_test.go
  106  backend-go/internal/adapters/batchobjects/objects_test.go
  217  backend-go/internal/adapters/batchobjects/restore.go
   52  backend-go/internal/adapters/batchstore/README.md
   39  backend-go/internal/adapters/batchstore/README.reuse.md
  146  backend-go/internal/adapters/batchstore/activate.go
  108  backend-go/internal/adapters/batchstore/allowance.go
  103  backend-go/internal/adapters/batchstore/artifacts.go
  241  backend-go/internal/adapters/batchstore/coalesce.go
  320  backend-go/internal/adapters/batchstore/coalesce_drain.go
  318  backend-go/internal/adapters/batchstore/commit.go
  161  backend-go/internal/adapters/batchstore/commit_test.go
  190  backend-go/internal/adapters/batchstore/completion.go
  114  backend-go/internal/adapters/batchstore/compute.go
   99  backend-go/internal/adapters/batchstore/compute_test.go
  287  backend-go/internal/adapters/batchstore/erase.go
   92  backend-go/internal/adapters/batchstore/erase_test.go
  244  backend-go/internal/adapters/batchstore/external.go
  283  backend-go/internal/adapters/batchstore/intake.go
  130  backend-go/internal/adapters/batchstore/migrate.go
  127  backend-go/internal/adapters/batchstore/migrations/001_batch.sql
    2  backend-go/internal/adapters/batchstore/migrations/002_projection.sql
  132  backend-go/internal/adapters/batchstore/migrations/002_reuse.sql
    1  backend-go/internal/adapters/batchstore/migrations/003_compute.sql
    1  backend-go/internal/adapters/batchstore/migrations/004_followup.sql
  166  backend-go/internal/adapters/batchstore/paid.go
  138  backend-go/internal/adapters/batchstore/paid_test.go
  191  backend-go/internal/adapters/batchstore/projection.go
   69  backend-go/internal/adapters/batchstore/projection_material.go
   99  backend-go/internal/adapters/batchstore/projection_test.go
  134  backend-go/internal/adapters/batchstore/replay_test.go
  148  backend-go/internal/adapters/batchstore/reuse_erase.go
   66  backend-go/internal/adapters/batchstore/reuse_resume.go
  191  backend-go/internal/adapters/batchstore/source.go
  162  backend-go/internal/adapters/batchstore/source_prepare.go
  234  backend-go/internal/adapters/batchstore/store.go
  203  backend-go/internal/adapters/batchstore/store_test.go
  304  backend-go/internal/batch/admit.go
   96  backend-go/internal/batch/admit_drain.go
  247  backend-go/internal/batch/admit_ingress.go
   53  backend-go/internal/batch/admit_resume.go
  171  backend-go/internal/batch/admit_source.go
  173  backend-go/internal/batch/admit_test.go
  231  backend-go/internal/batch/coalesce.go
   77  backend-go/internal/batch/coalesce_test.go
  120  backend-go/internal/batch/commit.go
  286  backend-go/internal/batch/commit_test.go
  168  backend-go/internal/batch/complete.go
  473  backend-go/internal/batch/compute.go
  258  backend-go/internal/batch/compute_test.go
  289  backend-go/internal/batch/erase.go
  157  backend-go/internal/batch/erase_test.go
  345  backend-go/internal/batch/followup.go
  471  backend-go/internal/batch/project.go
  336  backend-go/internal/batch/project_ports.go
  371  backend-go/internal/batch/project_test.go
  222  backend-go/internal/batch/provider.go
  183  backend-go/internal/batch/provider_test.go
  120  backend-go/internal/batch/recover.go
   99  backend-go/internal/batch/retain.go
   97  backend-go/internal/batch/retain_test.go
  209  backend-go/internal/batch/reuse.go
   90  backend-go/internal/batch/reuse_test.go
  208  backend-go/internal/batch/rules/admission.go
  103  backend-go/internal/batch/rules/admission_canonical.go
  156  backend-go/internal/batch/rules/admission_test.go
  279  backend-go/internal/batch/rules/coalesce.go
  193  backend-go/internal/batch/rules/coalesce_test.go
  313  backend-go/internal/batch/rules/complete.go
  227  backend-go/internal/batch/rules/complete_test.go
  105  backend-go/internal/batch/rules/complete_usage.go
  275  backend-go/internal/batch/rules/merge.go
  239  backend-go/internal/batch/rules/merge_test.go
  210  backend-go/internal/batch/rules/project.go
   75  backend-go/internal/batch/rules/project_hold.go
  117  backend-go/internal/batch/rules/project_test.go
  154  backend-go/internal/batch/rules/reuse.go
  115  backend-go/internal/batch/rules/reuse_test.go
  320  backend-go/internal/batch/rules/status.go
  263  backend-go/internal/batch/rules/status_test.go
   86  backend-go/internal/batch/status.go
  220  backend-go/internal/conformance/batchstub/kernel_input.go
   62  backend-go/internal/conformance/batchstub/kernel_silence.go
```

</details>

## Verification

`go build ./...`, `go vet ./...` and `go run ./tools/archcheck .` passed.
Race tests passed for the touched Go packages using private Postgres and
required Firestore emulator coverage. The Firestore manifest generator check
and focused Python owner pin, replay driver and index tests passed.
