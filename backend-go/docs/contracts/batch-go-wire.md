# Go batch wire contract, version 1

These internal RPCs connect the Python sync edge, Python GPU worker, CPU planner
and Go batch kernel. They use HTTPS and service OIDC with checked audience and
caller identity. The runtime selects the Firestore database and object namespace.
A request supplies data within that scope and carries no credentials, signed URLs
or arbitrary document paths. Requests and replies use JSON objects with
`version: 1`. Reject unknown versions and fields. Use finite JSON numbers for
capture timestamps and audio durations in seconds. Preserve the original binary64
capture value in Go and Postgres. Lease tokens are decimal strings of positive
signed 64-bit integers. RFC 3339 UTC strings carry instants such as custody
deadlines and lease expiry. Omit optional fields unless a field explicitly
accepts null. An absent speech measurement means unknown. A number of zero
means measured silence.

Use bounded IDs, reason codes and error bodies. Return 400 for malformed
protocol requests, 401/403 for authentication/authorization, 409 for lost authority
or a conflicting immutable write, 422 for valid envelopes with invalid batch
input, and 503 for an unavailable dependency or unresolved write. The edge
preserves the public retry response. Never log request/response bodies, object
references, user or segment IDs, transcript text or vendor error bodies.

## Admission

`POST /internal/batch/admissions` accepts one upload after Python archives
the original input, stages the exact audio bytes and freezes recognizer and
funding policy. The server checks the current owner pin and privacy authority and
verifies staged custody and any existing content claim. Python keeps an already
accepted legacy or Python-batch upload on its original path.

| Field | Meaning |
| --- | --- |
| `owner_id`, `engine_epoch`, `privacy_generation` | Authenticated owner, positive Go pin epoch and nonnegative privacy generation. |
| `upload_id`, `content_id` | Public job handle and stable content identity. Every retry uses the first acknowledged handle. |
| `lane`, `total_files`, `archive` | `fresh\|backfill`, original positive file count and an ordered list of original-file references. `archive` has an immutable generation per file. |
| `conversation_id`, `usage_period` | Optional bound assignment target and frozen accounting period, when stamped. |
| `binding` | `source`, optional `client_device_id` and `client_platform`, boolean `is_locked` and `private_cloud_sync_enabled`, `data_protection_level` (`standard\|enhanced`) and optional `language`. |
| `units` | Entire list of 1–128 staged siblings, in ordinal order. The owner, upload, epoch and generation are inherited. |

Each sibling carries `segment_id`, `ordinal` (zero-based), `capture_at`,
`duration_seconds` (0 < duration ≤ 7200), `unit_kind`
(`conversation\|capture_span`), `priority` (0 fresh, 1 recent, 2 deep),
`fresh_capture`, `audio` and `custody_deadline`. An object reference is
`{uri, generation}`, capped to the existing 2048-byte URI bound with a positive
generation. Source and assignment data include optional `conversation_id` and
`capture_source_conversation_id`. The latter is a privacy dependency.
Optional `timing_store` (`batch\|sync`), `capture_time_trust`
(`untrusted` or omitted), `language_receipt_enabled` (true or omitted) and
boolean `requires_compute_admission` follow the existing worker meanings.
The frozen choice is `route` (`parakeet\|provider\|silent`),
`funding` (`platform\|already_paid` for this cut), optional `recognizer`,
`language` and closed `route_reason`. The kernel verifies any paid exemption
through the authoritative receipt. GB-11 may be exercised in replay what-if only.
A source alias, coalesced upload, native record, WAL handoff or BYOK owner stays
on Python. The Go edge uses the existing retryable refusal for an unsupported
class under a Go pin.

Prepare the immutable owner/content/sibling set and its digest in Postgres.
The digest is SHA-256 of RFC 8785 canonical validated input, with edge defaults
resolved and the proposed public handle omitted. The input includes exact
object generations, sibling order, policy, binding and privacy authority.
For a repeated content key, identical input returns the original handle and
receipt. Changed input returns a conflict. Before activation the complete set is
inert. In one fenced Firestore transaction bind the content ledger to the pin,
generation, handle and digest. Activate all eligible siblings together in
Postgres, including durable holds without runnable compute. Admission responds
with `{version, disposition, upload_id}`. `accepted` and `cache_hit` use 200,
`busy` uses 409, `refused_422` uses 422, and `retry_503` uses 503. A known
existing owner claim can return its first handle even when it is still busy.
A response lost between bind and activate reconciles by reading the exact ledger
receipt, then activating, cancelling a definitively unbound preparation, or
retrying. A timeout provides no evidence of absence.

## GPU lease protocol

All routes below use `POST /internal/batch/compute/<action>` and are available
only to the GPU caller. Pull accepts `limit` (1–32), `backfill_slots` (0 through
limit), `max_item_seconds` (0 < ceiling ≤ 7200) and optional `wait_ms`
(0–1000, default 0). Python translates current pool capacity into these limits
before calling and skips the call when capacity is stale or zero. Go applies the
duration cap with the existing half-sample tolerance, reserves fresh slots and
claims fresh, recent and deep in priority order with tenant fairness. Filter
before claiming so an ineligible row consumes neither an attempt nor a slot.
A pull waits only while no usable claim is available. Wakeups prompt a fresh
claim, and the request deadline or cancellation ends the wait. Return 200 with
`{version, leases: []}` on an empty timed-out pull. Never hold a tenant barrier
or SQL transaction during the wait.

Each lease contains `owner_id`, `engine_epoch`, `segment_id`, `job_key`,
`token`, `attempt`, `lease_until`, `operation` and `item`. The item carries
the immutable worker input fields above, including the audio generation. The
remote scheduler translates it to the existing `LeasedWork` and preserves
lease identity across calls. The worker must honor the pinned input generation
and publish a generation-pinned encrypted result under the granted owner and
generation namespace. The claim and attempt come from the queue. Initial lease
duration follows Python's 120 s policy and the worker keeps its 20 s heartbeat.
A lost pull response is recovered at queue expiry. A repeat pull requests
available capacity and does not renew the previous claim.

The identity in each subsequent request is `owner_id`, `engine_epoch`,
`segment_id`, `job_key`, `token`. Resolve job and epoch on the server.
Accept changes only while the token matches and the lease is strictly later
than the database time. The admission capability protects the tenant barrier
while processing the request. It does not grant authority over a different
lease. The HTTP composition root performs global PA-2 claim; per-job inspection,
renewal and settlement go through the family capability-scoped port.

| Action | Request and result |
| --- | --- |
| `heartbeat` | Identity only. Return 200 with the new `lease_until`. Renew the live token without advancing the attempt. |
| `authorize` | For session GPU work, submit 1–4 identities once at flight admission. Only an unpaid, live reservation can transition to authorized. A duplicate request, including after a lost response, cannot grant again. Reply fields are `allowed`, `retry_after` and `held_reason` keyed by segment as in Python. |
| `recheck` | Same request and reply as `authorize`. Before each enforced ASR microbatch and recovery dispatch, verify the existing grant against the same owner, chunk and unexpired reserved token. Re-evaluate deletion, privacy and funding eligibility. Never renew, grant, release or charge. Missing decisions and unavailable endpoints fail closed. |
| `complete` | Identity plus `result`. If the unit requires compute admission, the sealed grant must match this token. Commit the receipt and enqueue its `batch_commit` successor atomically. |
| `fail` | Identity plus optional `quarantine`, `padded_retry`, `worker_failure`, `measured_held_vad_speech_seconds` and `worker_vad_receipt`. Validate existing Python evidence shapes and preserve the highest credible acoustic observation. Select backoff, quarantine or dead letter in Go. |
| `defer` | Identity plus optional `retry_after_s`, `held_reason` and `admission_refused`. For an authorized session GPU hold, refund the attempt and schedule retry on the server clock. Ungranted session releases keep the claim attempt. |
| `release` | Identity only. Apply the lease-expiry retry disposition with the attempt charged. |

On authenticated `recheck`, optional `X-Omi-First-GPU-Check` carries one
bit per lease in request order. A client may send 1 only on its first
pre-dispatch attempt after obtaining that grant. Spend the bit before
sending, including on timeout. Missing or malformed evidence keeps the
attempt chargeable. A retention or funding refusal can revoke authorization only with
both that bit and the unspent native SQL token. This never grants access.

Serve workerd with `recheck` and authorized GPU `defer` before updating Python
workers. Roll back workers first. Updated workerd advertises
`X-Omi-Batch-Recheck: 1` on compute HTTP responses; when a `pull` reply omits
that header (or a mid-flight `recheck` returns 404), the worker refuses to call
`authorize` so ungranted leases stay eligible for ordinary `Store.Release`
`defer` without consuming attempts or crossing the paid boundary. The worker
retries only transient transport and 5xx recheck failures (up to twice while
the lease allows). A denial, 404 or exhausted retry budget stops ASR and sends
a hold, never another grant request.

Only a live, matching, authorized `route='gpu'` reservation can take the
post-grant defer path. A hold returns it to `pending` with audio intact,
the grant and reservation cleared, and `ready_at` delayed by `retry_after_s`
(worker default 60 seconds). A proven first native funding refusal revokes
the grant and refunds the attempt before defer. Native grants that remain
authorized may have dispatched. Defer preserves the attempt and atomically
records one non-BYOK paid call without speech seconds. This includes recovery
refusal after an earlier permission. Other GPU holds retain the attempt
refund. Ordinary release cannot reopen any authorized route, including
vendors. Session deletion and privacy refusal block both authorized defer
and GPU retry. Neither is a retryable policy hold.

Sessionstore migration 018 requires manual installation after 015 and
before worker coexistence. Keep both migrations through binary rollback.
The trigger covers the legacy native GPU defer that decrements attempts
while clearing an authorized reservation. It preserves the attempt and
meters non-BYOK work. The current handler preserves attempts itself, so
its update cannot fire that trigger. The grant trigger arms
first-check evidence for newly issued legacy authorizations and prevents
regrant of a revoked reservation. Grants already outstanding at migration
lack proof and remain chargeable when dispatch is uncertain. A current first
funding hold is checked on lookup miss and on a missed conditional update
after Firestore. Releasing a revoked grant never enters the trigger.

A 409 on authorized defer triggers one same-token `fail` without quarantine
or worker failure evidence for compatibility with older workerd. Only a
`retry` receipt confirms requeue. This fallback uses the normal GPU failure
backoff and attempt cap. A conflict or dead letter is surfaced as a settlement
error. Abandoned grants still expire failed and meter platform-funded calls.

A result carries `operation` (the lease's stable operation ID), `object`,
`outcome` (`success\|silence\|no_recoverable_speech`), optional `speech_seconds`,
`worker_vad_receipt`, `language_receipt` and `worker_image_digest`. Reuse the
existing language and VAD receipt schemas, including measured VAD state and the
input URI hash. Speech seconds may be absent or null. Core result fields and all
optional fields present on both sides must match on a completion replay.
Settlement replies contain `{version, disposition, changed}`. Identical
completion under the original token returns 200 with `replay_same` and
`changed: false`, even if the claim expired after committing. Changed results
and stale unsettled claims get 409. Outside the authorized defer path, the remote scheduler maps
those conflicts to `False`, and maps an exact completion replay to `True`. Telemetry counts the
first committed transition. Provider STT runs outside this RPC, with a stable
`queue.OperationID(job_key, "speech")`, durable reservation before submit,
recovery by operation after uncertainty, and held custody when the vendor
cannot prove an outcome.

## Transcript planner

`POST /internal/batch/projection/plan` is a CPU-role, read-and-plan endpoint
called by Go under its job guard. Its request contains `unit` and the frozen
`upload` binding (identities, sibling IDs and projection metadata, excluding
unneeded archive references), `authority` (epoch, privacy generation and
source/target subject IDs), `entry` (sequence, predecessor, late flag, exact
capture position and result receipt), `applied_parts` (stable IDs and
digests), and `now` (the decision instant). Python reads the encrypted result
and required current user-document snapshots. It does no batch coordination
lookup and applies no user-document writes, paid calls or wakes.

The reply contains `edits` in apply order, or a closed `hold_reason` or
`retry_at` for an unavailable next effect. Every edit contains `part_id`,
`op` (`assign\|append_parts\|replace_parts`), `conversation_id`,
`expected_revision`, `digest`, `speech_seconds`, and a bounded `fields` patch
in the existing conversation schema. `expected_revision` is an opaque
snapshot version. A create needs an absence precondition. The part ID is stable
for a logical part across retries. The edit digest is SHA-256 of the canonical
authority, effect identity, precondition, op and payload. Bound plans by the
existing maximum of 128 parts per unit. The Go adapter validates each response
against its input authority and an operation-specific field allowlist. Plan
values exist in memory for application and are never written to queue metadata,
receipts or logs. A stale snapshot requires replanning from the last receipted
part. Bound immediate replans to three before queue retry. Invalid payloads use
the existing held disposition, and an active live writer or transient conflict
uses its respective yield/retry disposition.

## Durable receipts and fences

- Admission proof binds the owner pin, upload, generation and envelope digest.
  A prepared upload cannot run any sibling until it has that proof and has
  activated all siblings as one unit of work.
- The queue is the only authority for lease tokens and attempts. Its successful
  compute settlement saves the token-bound result and the commit job carrying
  the same immutable receipt in one transaction. The ordered merge advances
  its predecessor chain under the owner lock by exact `(capture_at, segment_id)`.
  Late appends retain original capture position. Projection advances
  `projected_sequence` only from its predecessor.
- The protected content ledger holds a part receipt at
  `batch_go.parts.<segment_id>:<part_id>`, addressed as a map key. It contains
  the exact plan digest, projection disposition, target identity, stable
  part ID and speech amount. The conversation effect and receipt commit
  together. The same effect and digest replay with no write. A changed digest
  for an already applied part conflicts. Use separately keyed status and
  completion receipts. The completion receipt covers sibling dispositions,
  accounting period and charged speech; retries cannot charge again.
- Each visible transaction checks the deletion marker, current Go pin and
  privacy generation, applicable source/target tombstones, and target/content
  preconditions. A worker with a lost lease cannot checkpoint an effect. The
  receiver also fences the write, including when the guard's session drops
  mid-call. K8 must qualify the stale-first-writer race before serving.
- Status for a Go-owned upload reads the protected ledger using the existing
  Python public response shape. A replay cannot regress visible status. Pending
  result availability is distinct from assignment, held projection and upload
  completion.
- Erasure fences new work and settlement before enumerating objects and deleting
  rows. Deletes match object generations. GPU actors lack a live Go queue guard.
  After the fence, wait the maximum lease plus ten minutes before the final
  prefix deletion and acknowledgment for that scope. A restore applies the
  out-of-database erase journal before reopening admission.

## Replay mapping

The wire shapes above are distinct from the comparator schema. Emit
`batch-decision/v1` from committed observations, and emit response dispositions
at the scripted public boundary. Never emit a transaction's speculative writes.
Use stable case owner/upload/unit references in replay and the comparator's
per-owner HMAC in live evidence. Preserve issued job, lease, result and intent
relationships. The comparator normalizes tokens by issuance order and uses
RFC 8785 with half-even millisecond decimal strings for seconds.

| Source | Comparator boundary and values |
| --- | --- |
| Admission response and activation | `intake` with disposition, sibling count and ledger outcome. Per sibling `admission` with disposition, kind, priority, privacy generation, route, own-key fact, duration and capture order key. Issue the public job handle once. |
| Compute claim and settlement | `lease` carries attempt, issued lease, and lease duration. `complete` carries result-ready/replay/stale, outcome, receipt evidence, and issued lease/result relations. Failure branches emit `retry`, `quarantine` or `dead_letter` with cause, attempt, hold and delay. |
| Provider and allowance | `recovery` carries intent state and service. Emit `stt_submit` and `stt_recover` external entries with identity and audio interval only for observed operations. GPU authorization emits `gpu_admit`; allowance produces `allowance_hold`, `_release` and `expire`. |
| Ordered append | `merge_commit` carries sequence, predecessor, late flag, watermark and any head-wait duration. Derive the owner's ordered append array from these commits. |
| Projection and follow-up | `projection_assign`, `projection_part`, `projection_hold` carry committed part IDs and disposition. Map each write to the comparator edit, including target, op, unit and part order, fields/status and HMAC transcript digest. Classify a live replacement by its actual resulting edit. `followup_ready` records the durable upload obligation and emits any observed enrichment wake or notification separately. |
| Completion and poll | `upload_complete`, `usage_commit` and `status_view` carry final state, charged speech, erased siblings or public status and poll class respectively. Actual usage uses the `usage_ledger` external entry. |
| Privacy and custody | `privacy_refusal`, `purge` and `retention_delete` carry generation, scope or object class and generation relation. Record external object writes/deletes when observed. |

Compare visible edits, ordered commits, per-unit speech, public status and paid
operations strictly. Side-local paths, raw queue steps and row versions are
evidence only and must obey the comparator's value-free logging policy. GB/PB
registry entries are proposed what-if outcomes until approved. The base
wire has no record or WAL boundary for the first cohort.
