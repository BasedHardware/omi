# Historical enrichment parking

David's 2026-11-04 ruling limits enrichment to the past three days.
`ENRICHMENT_MAX_AGE_HOURS` defaults to `72`; invalid or negative values retain
72 and `0` disables new parking. A conversation's `created_at` OR its obligation's
`first_pending_at` older than that window is enough to park it. Missing timestamps
are unknown and do not prove age.

The enrichment endpoint checks age on the database executor before borrowing a
callback slot. The Firestore outbox claim, sweep and summary-debt repair enforce
the same rule. Parking is a CAS on an unleased row: retain identity, version,
policy and custody metadata, mark `age_gate_parked=true` and
`deferred_reason=age_gate_72h`, clear the due time, set dormant, and rotate the
task token. The task answers HTTP 200 and old deliveries become stale. Nothing
is deleted and no LLM call is made. Existing active leases finish under their
existing fences; the age gate does not cancel a running worker.

Marks, sweeps and debt repair never reopen parked rows. A new append to an old
conversation therefore cannot repeatedly recreate its wake. First-summary
deadlines remain retained as debt, but this explicit historical-work ruling
suspends their processing while parked.

Rollback stops new parking by setting the value to `0`. It does not automatically
resume the parked population: the lead must separately unpark bounded batches
after the serving configuration permits their age. Increasing the window admits
older work; decreasing a nonzero value parks more work, not less.

An unpark operation must re-read the row under CAS, verify the exact parked
token and absence of an active lease, honor privacy fences, then clear the age
marker/defer reason, set dormant=false and due_at/task_due_at=now, rotate the
token and enqueue the persisted handler binding. A failed enqueue leaves durable
due debt for the normal sweep. Keep both the original first_pending_at and the
custody/policy fields. No deletion, generation reset or synthetic completion is
part of unpark. The operator must keep a private checkpoint and counts-only
receipt; never print identities.

Run `backend/scripts/unpark_enrichment_age_gate.py` from the operator checkout.
Discovery requires the `enrichment_age_gate_unpark_newest` index to be ready.
Before planning and again before applying, confirm the effective age window of
the production workers that enforce the gate. Pass it as
`--serving-max-age-hours`, after the serving rollout has reached all relevant
workers. Use `0` only when the serving gate is disabled. The tool checks each
row against the supplied window. With a bounded window, rows with no valid age
timestamp are refused. A summary block on either the obligation or conversation
also prevents unpark. The receipt includes the confirmed window and the fixed
`based-hardware` project. Apply sends Cloud Tasks in
`based-hardware/us-central1` using each row's persisted handler binding.

Dry-run accepts the `ro-prod` and `prod-operator` tiers. Pass `--next-file` in a
pre-existing private directory under `/Volumes/Ephemeral/scratch`. On hosts
without that path, pass `--scratch-root` with an existing operator-owned
directory with mode `0700` on local scratch. The checkpoint parent must also
have mode `0700` and resolve within that root. The CLI checks the output path
before opening Firestore and reports the discovered row count as `rows_scanned`.
Input refusals use a short reason
code where available. Runtime failures include the exception type. For example,
`FailedPrecondition` during discovery can indicate that the index is still pending.
For apply, use the `prod-operator` tier and repeat the page inputs with
`--apply --approve-plan-sha256 <dry-run digest>`. A changed page or window returns
`plan_changed` with no row write, enqueue or checkpoint update. Run a fresh
dry-run on the same input before approving again. A concurrent token change
after apply has matched the digest is fenced inside the transaction. Keep the
input cursor until the page is settled, then use the output file as
`--after-file` with a different `--next-file`. An empty page resets the cursor.

## Held backlog summaries (`held_backlog_summaries`, off)

Only a **new** legacy conversation created from a late result that spent a
backlog token or waited at least a day ready behind the merge head can qualify.
The projection stamps its first outbox row only while the owner's
`held_backlog_summaries` flag is enabled. Coalescing an append removes the
marker. Parked history stays parked. No unpark, replay or change to the normal
72-hour rule is authorized.

### What one exception buys

The privacy-fenced direct claim is the only admission authority. Its last reads
recheck the paid plan (and refuse BYOK owners), the source conversation and the
prepaid credit. They then charge one attempt (`ATTEMPT_MICRO_USD`, $0.15) in the
same commit as the lease. The source must be Python-owned and unsummarized, with
no user edits. It must not be locked, deleted, discarded, local-only,
privacy-restricted, empty-output-blocked, a v3 recording or derived card, an
idle-backlog row, a merge survivor, a redirect or live-owner work, and it must
be at most two hours long. Each revision allows at most two charges.
Timeouts, crashes and rollback never refund a charge.

The lease carries the committed charge into the consumer, which runs
`ProcessingTrigger.HELD_BACKLOG_SUMMARY`. Relevance is assessed as for any sync
append. The historical placeholder short-circuit is bypassed for this trigger
only. The run is first-party and summary-only: no apps, memories, tasks,
reminders, folders, goals, webhooks or lazy effects. A transcript over 200,000
characters is refused before any model call. The notes call makes one managed
dispatch with an 8,192-token output cap, and the relevance check one with a
2,048-token cap. Neither has an agentic writer, escalation, route reroute or
SDK retry. `tests/unit/test_enrichment_held_backlog.py` recomputes the $0.15
price from the rate card: both calls at their caps, each with one gateway
retry, plus 20%. Claims fail closed while
`conv_structure` or `conv_discard` route anywhere but the priced model. Provider
cost is recorded under usage feature `held_backlog_summary`.

### Campaign and spend ceiling

Spend comes from `held_summary_credits/paid_legacy_v1`, which has exactly
`enabled` (bool), `ceiling_micro_usd`, `overhead_micro_usd` and
`debited_micro_usd` (integers). Release creates it once with the approved
**$20 lifetime ceiling including overhead** (`ceiling_micro_usd=20000000`), the
overhead reserve and `debited_micro_usd=0`, then turns on the flag for the
approved cohort. Workers move blocks of eight attempts from the ceiling into
`paid_legacy_v1-prepaid-NN` shards and charge attempts from a shard. Below 256
attempts of capacity there is one exact shard. Larger ceilings spread over up
to 16 shards, so the campaign document is written once per block, not once per
attempt. Nothing is pinned to a build: a deploy keeps spending the same credit.
Workers never create, reset or refund the campaign. A missing or malformed
campaign admits nothing.

Raising the ceiling is the only change needed to spend more, and it needs a
separate approval. Lowering it stops new refills but does not claw back
credit already moved into shards. Each committed claim reads at most four
documents (plan, source, campaign, shard).

### Operation, measurement and stop

`omi_held_backlog_summary_total{outcome,reason}` counts `eligible`, `admitted`,
`denied` (by reason), `duplicate` (a summary already landed, so nothing was
charged), `persisted`, `discarded` and `failed`.
`omi_held_backlog_summary_charged_micro_usd_total` counts charges. Neither has
user or conversation labels. At +1h and +24h Pipeline (SCA-2015) reports created,
charged, summarized, Home-visible and failed conversations and actual provider
spend against charges. A lease or a charge is not evidence of visibility. Bring
results to David before any expansion. Review by 2026-12-27.

Stop by turning the flag off: no new exception is admitted, and leases already
running finish within their charge. Parking, ordinary enrichment, demand
scheduling and the legacy runner's refusal are unchanged. Setting `enabled=false`
on the campaign also stops new charges. Leave completed summaries in place.
