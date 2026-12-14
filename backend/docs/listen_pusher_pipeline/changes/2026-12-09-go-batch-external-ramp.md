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
| `omi_batch_rollout_intake_total` | Python sync edge, once per logical attempt at the selected engine's final admission boundary. A new or replayed durable receipt is `ok`. A failed attempt to obtain one is `error`. Go multipart RPCs count as one attempt at the edge. | `engine=go\|python`, `outcome=ok\|error`, `serving_revision` |
| `omi_batch_rollout_session_total` | Shared Python enrichment consumer, for claimed, stamped first-summary work. Counts a processed callback as `ok`, and dependency retries, unavailable or unreadable output, or uncaught failures as `error`. Ordinary custody deferrals, lost claims and superseded work do not count. The label identifies the engine that produced the obligation. | `engine=go\|python`, `outcome=ok\|error`, `serving_revision` |
| `omi_batch_rollout_completed_units_total` | Workerd and Python scheduler. A new fenced settlement of a successful compute unit counts once in each engine, including silence and no recoverable speech. A replay of the same settlement adds zero. The counters measure each engine's native unit and can include work outside the external comparison cohort. | `engine=go\|python` |
| `omi_batch_rollout_closed_to_summary_seconds` | Shared Python summary commit path. Observe the first usable durable summary for a stamped obligation, measured from the later of the recorded admission and persisted conversation finish. Both engines use the existing closed-to-summary bucket boundaries. Older obligations without an admission stamp have no observation. | `engine=go\|python`, `serving_revision`, `le` on buckets |
| `omi_batch_rollout_failures_total` | Python, on the engine-fence rejection or failed handback. The explicit `go_admission_required` reason records the typed exception. Malformed pins, conflicting custody and other handback failures have separate reasons. An acknowledged drain in progress does not increment a failure. | `engine=python`, `reason=go_admission_required\|invalid_engine_pin\|custody_conflict\|handback_error`, `serving_revision` |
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
do not qualify the comparison. In particular, Go adapter billing does not
join to the same logical units as Python, and the finish clock must be checked
against last speech and control eligibility across engines. The current
session and completion counters do not constitute an external-cohort census.
The proposed 15-minute intake/session/units/latency floors remain unverified
at 2% (50/50/50/5), 25% (500/500/500/50) and 100% (2,000/2,000/2,000/200).

After review and a dark deploy, Release should record the serving Cloud Run
revisions and GKE image digests and the adoption time. Collect a fresh
read-only GMP window pinned to those targets, including all zero-initialized
failure reasons. Confirm that positive observations have the required
population and clock semantics before using any floor. A normal Release
revert rolls back the instrumentation.
