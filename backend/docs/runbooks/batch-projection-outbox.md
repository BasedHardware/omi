# Commit-triggered batch projection

`BATCH_PROJECTION_OUTBOX` defaults on. Normal merge and source-alias fallback
atomically stamp a due obligation on the existing result document. The segment
ID and immutable owner log sequence identify a commit. Release and privacy
resume can rearm that slot in their existing transactions and invalidate a
previous claim. The scheduling fields contain no transcript, audio reference,
conversation identifier, or billing state.

Serving enqueues a bounded in-process hint after its commit succeeds. Hints use
up to half the queue, leaving room for the elected scan to recover missed wakes.
The GPU pump has no projector. Its stamped commits are found by the elected due reader
through the same index that recovers lost serving hints. The `ef42ee8` GPU
image and earlier backend writers produce unstamped results. All legacy
assignment, finish and follow-up readers still cover them.

The outbox supervisor starts on a batch-serving or dedicated projection pump
process whenever the outbox switch is on. A batch-serving process continues
outbox discovery with the legacy projection sweep disabled. This keeps the
projection and first-summary policy stamps on their owning serving roles.
All scanners share one strict `projection_outbox_scan` lease per namespace. A holder confirms its
token after reading a bounded `kind, due_at, document ID` page. Loss of the token discards
the page. Already-admitted delivery has its own 180-second claim and can finish
through a leadership change. A crashed worker leaves retryable debt at claim
expiry. Claims and settlements modify only scheduling fields on an existing
result. The existing assignment, privacy, ledger, enrichment and accounting
fences apply separately on every attempt. Legacy and outbox follow-up workers
share the existing process-wide follow-up slot budget.

The consumer defers predecessor, claim and Firestore transaction contention for
10 seconds and retries other unfinished assignments after 60 seconds. For
persisted or ready receipts, it honors a future `projection_followup_due_at`.
Other unsuccessful finishes use the configured follow-up backoff, with a
60-second retry when that setting is zero. Outbox settlement owns this retry
clock. A pending predecessor also uses the existing owner replay path, which
can find unstamped commits from older writers. A ready multipart receipt can
still owe work for siblings. Only canonical completion settles it as completed.
A durable quarantine parks the obligation for the existing held/release owner.
An expired claim on a completed result settles from the result state without
replaying publication or accounting. Privacy purges retain their existing
ordering-edge or deletion behavior and scheduling fields follow result retention.

Claim tokens fence scheduling updates and acknowledgements. The canonical
projection session also validates the token when it reads the result inside its
transaction, and the outbox rechecks it after accounting and before the Redis
fair-use call. In-flight external calls rely on the existing idempotency keys.
Binding, ordering, privacy, receipt and ledger checks still govern canonical
mutations and replays.

When three consecutive oldest-first polls fill every available slot with work more than
60 seconds overdue, the leader spends its fourth poll on recently due obligations.
It uses the available page budget on the same due index in ascending order,
starting after both the last old page and the five-minute lookback. The next poll
returns to oldest work even if the recent page was empty or its read failed.
This also applies with one free slot. A new lease starts with oldest work.
The recent poll cannot certify coverage for legacy readers.

There is still one due-page query per poll, within its existing row limit. While
old pages stay saturated, the reader spends three polls on the oldest work and
one on the recent range. Healthy and partially filled oldest pages keep their usual cadence.
The five-minute lookback covers ordinary scan-lease failover. This is a share
of scan capacity. At 200 free slots and a five-second poll interval, its nominal
cold-mode ceilings are 30 oldest candidates/s and 10 recent candidates/s before
query time. A full worker queue delays scans, restamped obligations can return,
and older debt remains on the oldest path.
Rows from writers without an indexed obligation still need legacy discovery.

## Compatibility and release

- Check the number and age of due rows before starting the first reader. A
  single replica can win the shared lease and process work for every owner in
  the namespace. To measure recovery on its own, use an isolated namespace
  with representative backlog and keep the normal scan interval for the comparison.
- A live lease and a due query that succeeded recently and is keeping up
  certify the backstop. The mark expires within 30 seconds of a stalled scan.
  A row needs its own valid obligation before a compatibility page skips
  policy lookups and projection transactions. No fleet-wide completeness
  assumption, writer backfill or committed-time cutoff is used.
- Older projection binaries can consume any result through the same durable
  receipt and accounting fences. Older reactivation writers can leave no active
  obligation. These rows remain visible on the legacy pages. An updated writer
  with the switch off clears the previous due time and claim on a reactivated
  row, so readers that still have the switch on leave it to legacy discovery.
- Follow-up due-clock coverage and its marker retain their own admission.
  #25314 still classifies async finish receipts. The #25596 overlap observer
  continues to count every returned legacy follow-up row, including those
  subsequently skipped. #25555's keyset parity holds on the raw page and
  #25623's refused-head disposition stays with the canonical projector.
- Verify both stage-specific Firestore composite indexes are READY and queryable
  before a fleet rollout. The doc-mode Postgres adapter mirrors due selection
  for qualification. Firestore remains the serving effect store.
- Rollback sets `BATCH_PROJECTION_OUTBOX=false` on the relevant readers and
  writers. Assignment, finish and follow-up discovery proceed on the original
  result and receipt state. Keep the scheduling metadata and result retention.

## Read and write accounting

Result-row stamps add zero document writes to a merge transaction. A delivered
row normally adds one claim and one scheduling settlement, inferred at about
3.03 million writes per day at the design record's 1.516 million daily commits.
When a direct wake or compatibility worker completes an unclaimed result first,
the normal completion transaction also clears its due marker. This avoids a
later cleanup write. A dispatcher that already holds a token still settles it.
Retries, index-entry maintenance, scan leases and coverage reads add cost. Earlier binaries'
compatibility pages still return stamped documents, and new readers also pay
for raw pages. The avoided work is the downstream policy, assignment and
follow-up probing of covered rows, particularly while their due time is in the
future. Production net savings are unmeasured.

Keep the existing oldest-unfinished projection gauge on the full result view.
For release qualification, compare matched read origins, writes, completed
units and audio, projection age, partial latency, and transaction failures
across the full writer/reader roster. The local outbox outcome counter
`omi_batch_pipeline_projection_outbox_total` uses bounded disposition labels.

### Follow-up read reduction

Both `FIRESTORE_READ_LEVERS` entries default to 100 and use the owner for
percentage rollout. Set either entry to `0` in the serving role's JSON map to
restore its previous reads. Preserve the other entries when editing the map.

- `projection_attempt_hint_reuse` reuses the discovery job and result snapshots
  for a page-stamped attempt unless the binding has a completed privacy proof
  on that page or claimed-sibling skipping is enabled. The check transaction
  decides whether to capture a new proof from its own snapshots. A pinned
  policy on a raw Firestore job can serve later steps directly. Owed, targeted
  and requeued attempts still fetch their initial job and result.
- `projection_check_lazy_owner` defers the owners read in read-only checks
  until the predecessor check needs it. Assignment, empty receipt persistence
  and source aliases retain their eager reads.

Compare `omi_firestore_billed_reads_by_caller_total` for the projection `read`
and `prepare` call sites and for `database.batch_pipeline_policy:commit`.
Transaction reads previously attributed to `database.batch_pipeline_store:get`
now use the callback's module and function. The batch cost rules include the old
label and the new batch, record recovery and sync hold callbacks. Use `omi_firestore_transaction_attempts_total`
to compare attempts started by `run_transactional`, including fresh-transaction
retries and SDK replays within the same invocation.

Use `omi_batch_pipeline_projection_followup_outcomes_by_source_total` for
`discovered`, `owed`, `targeted` and `requeued` attempts. The existing outcome
counter retains its original labels and also covers discovery skips. The
`omi_batch_pipeline_projection_hold_field_changes_total` counter records changes
to `projection_state`, `projection_finish_due_at`, `projection_finish_backoff_step`
and `projection_followup_due_at` after each successful quarantine hold commit.
