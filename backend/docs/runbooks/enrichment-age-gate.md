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

## Held backlog exemption (rule `held_backlog_summaries`, off)

Speech the provider backlog gate releases is days or weeks old. On the legacy path
each released piece becomes a conversation with a stand-in title, and its row
parks here, so Home files it as noise. The per-account rule
`held_backlog_summaries` exempts those conversations for paid owners:

- **Marker.** When the rule admits the owner, the batch projection stamps
  `held_backlog_capture=true` on the enrichment row of a conversation it
  *created* (never an append) from a held result: the result took a backlog gate
  token (`backlog_release`), or its transcript sat ready a day before merge
  committed it (a result queued behind a held head). Logic:
  `utils/enrichment/held_backlog.py`.
- **Exemption.** Where this gate would park a marked row, it does not when the
  rule is on for the owner, the commercial plan is paid (active, or inside a paid
  period; promotions never count) and the conversation is not a v3 recording
  row. An unreadable plan parks as before. Counter:
  `omi_enrichment_age_gate_held_backlog_total{outcome}`.
- **Rows parked before the rule.** Add `--held-backlog-since <ISO time>` to the
  unpark script. Discovery then pages the result log's catch-up commits since
  that time (index `fresh_capture, committed_at`) instead of the parked index,
  and plans only outbox rows of conversations a held result created. The age
  window check is replaced by the same exemption (`experiment_off`, `unpaid`,
  `v3_recording` refusals), the digest names
  `enrichment-held-backlog-unpark-v1`, and apply unparks with the marker so the
  worker gate does not park the row again. Turn the rule on for the owners first.
- **Home.** A re-woken legacy row stays in Home's noise bucket until its summary
  lands; the summary clears the stand-in provenance and the row reads `ready`.
- **Rollback.** Remove the rule's accounts. Marked rows that have not run park
  at their next wake; summaries already written stay.
