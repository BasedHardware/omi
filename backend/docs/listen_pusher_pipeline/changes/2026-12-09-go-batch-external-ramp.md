# External Go Batch cohort

SCA-7612 adds the `prod` runtime `go-batch-bucket-percent` control. The shared
ramp reader caches it for 30 seconds. Missing or failed reads close external
admission. Step 0 continues to use its one-UID secret and its original budget.

An eligible ordinary batch upload can enroll its owner after the Python custody
and privacy checks. Enrollment requires dark legacy intake, the transactional
account authority writer, and workerd readiness. The first enrollment checks
the exact upload receipt in the pin transaction. Existing Python receipts keep
their owner. Established external owners use one additional edge pin read per
upload and no per-unit pin reads. An out-of-bucket owner adds no edge pin read.

After serving adopts an explicit 0%, an external owner retry uses the Python
ownership fence to start handback. Workerd serializes the seal against incoming
appends and rejects the sealed epoch. It waits for accepted session work to
settle and for publication and summary dispatch to finish. It then pages the
original sync-content-to-Go-handle receipts into the Python ledger. Until that
copy finishes, the pin stays parked. An already parked owner can finish
handback even after the ramp increases again. The Step 0 UID is excluded
from these transitions.

Multipart uploads acquire Go custody atomically when the final part completes
the manifest. A seal between parts leaves the phone responsible for retrying
its original upload. Uncommitted staged objects are collected through the
existing workerd privacy purge loop. Privacy projections and notices follow
the durable Go custody marker even if the account authority writer is off.

Enable the control only after the protected Step 0 and erase-barrier gates,
serving reader adoption, and workerd schema migration. The guard reports
serving adoption of zero separately from owner handback.

Workerd exports intake RPC outcomes, successful completed units, session
publication and summary-dispatch attempts, and the existing Firestore operation
counts. Its PodMonitoring target carries the pinned image revision. Summary
delivery exports Go Batch closed-to-summary observations at the durable summary
boundary. Backend intake also exports attempted custody handbacks separately
from the runtime percent gauge.

## Rollback telemetry contract (SCA-9063)

The instrumentation can serve with external admission at 0% and both
native-record switches off. Zero-initialized counters and histograms establish
scrape coverage before traffic reaches a lane. Check series presence and the
serving revision before calculating increases. A present zero provides no
samples for promotion.

| Metric | Emitter and event | Metric labels |
|---|---|---|
| `omi_batch_rollout_intake_total` | Python sync edge, once per logical attempt at the selected engine's final admission boundary. A new or replayed durable receipt is `ok`. A failed attempt to obtain one is `error`. Go multipart RPCs count as one attempt at the edge. A Go send that could not leave within 25 s of its cohort check is `deadline` (SCA-9064). Python attempts carry `reason`, the first `enroll_external_owner` exclusion that kept the upload on Python (`journal`, `byok`, `repair`, `release`, `held_decode`, `coalesced`, `record_target`, `prior_content`), else the owner gate (`handback`, `legacy_mode`, `batch_disabled`, `session_closed`, `step0`, `cohort`, `other`). Go errors carry the [bounded failure reason](../batch-pipeline.md#batch-worker-admission-refusals). Go ok and deadline series leave it empty. `BATCH_PIPELINE_PYTHON_INTAKE_REFUSE=true` answers prior-content and missing-span repair uploads with the retryable 503, stops new coalescing holds and leaves allowance-held units parked. | `engine=go\|python`, `outcome=ok\|error\|deadline`, `reason`, `serving_revision` |
| `omi_batch_rollout_session_settlements_total` | Python enrichment on the serving task handler, once per stamped canonical first-summary obligation. The first usable summary commit counts as `ok`. The durable exhaustion of the lifetime empty-output budget counts as `error`, using the existing conversation transaction. Retries, deferrals, unreadable input parks and per-revision empty-output parks remain delivery diagnostics. A later recovery may still produce a summary and close-clock sample. The engine label identifies the producer of the obligation. | `engine=go\|python`, `outcome=ok\|error`, `serving_revision` |
| `omi_batch_rollout_completed_units_total` | Workerd and Python scheduler. A new fenced settlement of a successful compute unit counts once in each engine, including silence and no recoverable speech. A replay of the same settlement adds zero. The counters measure each engine's native unit and can include work outside the external comparison cohort. | `engine=go\|python` |
| `omi_batch_rollout_closed_to_summary_seconds` | Shared Python summary commit path. Observe the first usable durable summary for a stamped obligation from the canonical `sync_recorded_end_at` written by either assignment engine, or explicit `last_speech_at` when that receipt is absent. The close must agree with the effective persisted finish and pass clock validation. Both engines use the existing closed-to-summary bucket boundaries. | `engine=go\|python`, `serving_revision`, `le` on buckets |
| `omi_batch_rollout_close_clock_total` | Same commit path. Counts the clock evidence for each first durable summary on a stamped obligation, including coverage gaps. | `engine=go\|python`, `outcome=observed\|missing_clock\|finish_mismatch\|invalid_clock`, `serving_revision` |
| `omi_batch_rollout_failures_total` | Python counts fence rejections as `go_admission_required` except at ordinary sync (`handles_external_handback=True`) when `go_batch_external` is exactly `True` and the pin is `to_go`, `go`, or `to_python`. This expected retry or handback still rolls back the Python transaction and increments `python_intake_error`. Malformed pins, custody conflicts and handback failures have separate reasons. | `engine=python`, `reason=go_admission_required\|invalid_engine_pin\|custody_conflict\|handback_error`, `serving_revision` |
| `omi_batch_handback_failures_total` | Python counts each handback attempt that raised, once, under a bounded reason (no ids or messages). Zero-initialized for every reason at import. | `reason=timeout\|connection\|auth\|malformed_reply\|http_status\|missing_receipt\|receipt_mismatch\|other_workerd\|other_local`, `serving_revision` |
| `omi_go_batch_custody_failures_total` | Workerd, at external admission or seal. A stale sealed epoch and a conflicting existing manifest have distinct reasons. Seal store failures and sealed-receipt read failures are separately visible. | `reason=epoch_sealed\|receipt_conflict\|seal_error\|sealed_receipts_error` |
| `omi_go_batch_session_store_billed_reads_total`, `omi_go_batch_session_store_billed_writes_total` | Workerd session Firestore adapter, billed-equivalent document reads and successful writes on existing RPCs. These include session-store work across units, retries, and maintenance. Python has existing billed operation counters by caller, but this Go adapter boundary and those Python selectors have different coverage. | none |

Cloud Run `serving_revision` is the emitting container's `K_REVISION`.
Pair it with the collector's service identity and Release's Cloud Run traffic
receipt. Workerd and dedicated Python Batch worker series use GMP
`service_name` and `revision`, with `revision` sourced from the first 40
hex characters of the pinned image digest on the pod. Where a Python service
runs on GKE, use its verified scrape target and image binding. Read the
engine label for work ownership and the serving revision label for image
provenance. Use a window wholly inside one verified serving revision
per involved writer or consumer. Application labels carry no owner, upload,
job, epoch, conversation, or session identifier.

The 07:34 UTC GMP readback on SCA-7612 and the SCA-4373 qualification receipt
leave the comparison open. Go adapter billing needs a crosswalk to the same
eligible logical units as Python and complete billed-operation receipts.
Clock coverage and the eligibility of the session and completion observations
still require a matched census.
Each closed-to-summary observation is a first usable summary with an accepted
close clock. Use the close clock outcomes to measure clock coverage.
An enrichment obligation may collect audio from
multiple compute units. Reconcile those populations in the paired replay
before using either as an eligible-unit denominator. Bind the session selector
to `omi_batch_rollout_session_settlements_total` on revisions that emit it.
Historical `omi_batch_rollout_session_total` series include attempt and park
semantics and must be excluded from the settlement window.
If a terminal commit times out, the handler checks its unique receipt up to
twice within a three-second RPC budget. Exclude windows with the handler log
`event=batch_rollout_session outcome=unconfirmed` from qualification. Both
reads failed and the error counter may undercount committed settlements.
The Go external-upload publisher records the session capture end on its
placeholder and later publications. A session with an untrusted chunk clock
is excluded from latency observations.
Preserve-live worker image rolls patch the existing `omi_image_revision`
label in the same CAS as the image. Rollback derives the label from the
restored digest, including when the pre-roll label was stale.
The proposed 15-minute intake/session/units/latency floors remain unverified
at 2% (50/50/50/5), 25% (500/500/500/50) and 100% (2,000/2,000/2,000/200).

After review and a dark deploy, Release should record the serving Cloud Run
revisions and GKE image digests and the adoption time. Collect a fresh
read-only GMP window pinned to those targets, including all zero-initialized
failure reasons. Confirm that positive observations have the required
population and clock semantics before using any floor. A normal Release
revert rolls back the instrumentation.

## Worker replay

Run `go run ./cmd/batchcompare -rollout -python <python.json> -go <go.json>
-python-commit <full-python-sha> -commit <full-go-sha> -output <new-report.json>`
from `backend-go`. Both input implementation SHAs must match the requested
commits. The report records both verified SHAs. Keep
the paired input and output paths outside Git worktrees. The report includes
aggregate coverage, billing and cumulative latency buckets and omits replay
keys. Exit 1 indicates incomplete cost or clock evidence. Exit 2 indicates
invalid input or a report error.

Each engine's JSON has the implementation SHA, the canonical eligible
population (`units`), billed operation receipts (`operations`), an
independently measured billed total (`billed`), a unit-level cost coverage
list (`cost_observed_units`), and summary receipts (`summaries`). The cost
coverage list includes units with explicitly observed zero operations and
failed units with complete cost evidence. Unit receipts contain `outcome`
(`retry`, `failed`, or `settled`) and an RFC3339 `at` timestamp.
Repeated settlements of a unit count once. Operation receipts contain
`receipt`, `kind` (`reads` or `writes`), `count`, and the beneficiary
unit keys in `units`. Sort distinct beneficiaries by canonical key, divide
evenly in whole operations, and give one remainder operation to each of the
first keys until exhausted. Receipt replays count once; retries that incurred
new billable work use a distinct receipt. An empty beneficiary list is
unattributed cost. A replay may qualify measured zero only with complete
unit coverage and independently measured zero totals.

Summary receipts are grouped by canonical close key and contain RFC3339
`capture_end`, `finished_at` and `durable_at`. Replay uses the earliest
durable receipt, compares both engines' canonical close clocks, and requires
stored finish to match before counting the observation. A later reprocess
cannot replace an incomplete or conflicting first receipt.

Build the crosswalk from the same prepared unit inputs or a verified durable
lineage export. Python's ordinary scheduler keys use content ID plus ordinal.
Go's session keys use authenticated owner, capture start and a hash of chunk
bytes. The upload receipt alone does not establish one-to-one unit identity
when chunking differs. The replay tool checks the supplied mapping and
observations for coverage and reconciliation. Production qualification still
requires an exporter that can prove those inputs for both serving engines.
