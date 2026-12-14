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

## Held backlog summary pilot (off)

Only a **new** legacy conversation created from a late result that spent a
backlog token or waited at least a day ready behind the merge head can qualify.
The projection stamps its first outbox row only while the owner's
`held_backlog_summaries` flag is enabled. Coalescing an append removes the
marker. Leave parked history alone. No unpark, replay, paid expansion or
change to the normal 72-hour rule is authorized.

### Before enabling

Release owns SCA-8765. Keep the experiment off until every eligible producer
and consumer is on the reviewed build, with the same route, pricing and retry
limits. Demonstrate that **every** billable pilot dispatch needs a committed
claim. Bound one whole attempt including all model calls, nested retries,
fallbacks and input/output limits. Reserve a separate worst-case overhead for
the bounded cohort and window including preflight, denied or aborted claims,
all retries, reads, writes, tasks and measurement. Preflight nominates from
existing metadata. Each direct transaction attempt adds up to three point
reads (ledger, plan and source). Unmarked rows add none. Check expiry again
after the last read before staging a debit. Averages cannot serve as upper bounds.
If a bound or the dispatch proof is missing, stop here.

After the separate production write approval, provision the single durable
Firestore document `held_summary_pilot/paid_legacy_v1` once. Use the exact
40-character `release_sha`, `route=legacy_enrichment_v1`, the verified
cost and dispatch evidence digest `proof_sha256`, a Unix `expires_at`,
`enabled=true`, and integer micro-US dollars for `overhead_micro_usd`,
`dispatch_micro_usd` and `reserved_micro_usd` (zero only at first creation).
Do not rotate the document or reset the amounts. Keep pricing, overhead and
attempt charge fixed. A build, price or route change requires a new proof
and must carry forward the full accumulated liability.

### Operation and stop

Enable only for the approved paid cohort. The privacy-fenced direct claim
rechecks the stored subscription, recording type, ownership, current summary
and budget before awarding a lease. Each new attempt reserves its full charge
in that transaction, up to **$20 total including overhead**. Timeouts, retries,
process restarts and rollback never refund previous charges. Other claim
routes park expired candidates. Existing ordinary enrichment is unchanged.

Stop by disabling the ledger, then the flag. A leased attempt may finish
within its reservation. Drain old consumers before changing routes or builds.
Never use a prior permissive build with the flag enabled. Leave completed
summaries in place. At +1h and +24h Pipeline (SCA-2015) reports fixed-cohort
counts for created, reserved attempts, summarized, Home-visible, failed,
actual all-in spend and outstanding liability. Reconcile duplicates by
conversation. A candidate counter or a lease is not evidence of visibility.
Bring results to David before any expansion. Review by 2026-12-27.
