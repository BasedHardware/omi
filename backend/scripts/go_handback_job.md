# Private receipt handback for #29267

This [seal-only transfer](../docs/listen_pusher_pipeline/changes/2026-12-23-private-seal-handback.md)
has no dispatcher, HTTP route or standing permission. It cannot run
until Release supplies the authenticated controller described below. The
[ordinary operator](go_handback_pages.md) and the protected Step 0 task must
never be used for this set. The ordinary workerd seal may create a tenant or
settle orphaned chunks. This task calls only the dedicated SQL seal.

## Admission

Use the train lock and sole serving Sync digest selection from
[Step 0](../../.github/scripts/run_go_batch_step0.sh). Deploy a separate
`backend-sync-handback-29267` Cloud Run Job with that reviewed image, provider
metadata, dedicated task identity, one task, parallelism one, no retries and
the same private network. No service impersonation or overrides. Keep dumps,
tracing, SDK logging, subprocesses and customer details out of output.
Resolve the following only in the trusted process.

* Verify the exact reviewed image, scripts, provider execution and immutable
  operator approval through the controller. Pin the only serving Sync
  revision at 100%. Inventory all API, workers and all-role Python revisions
  including tags, backfill, integration and outstanding requests, plus every
  apid pod and operator. Include backend-listen, pusher, listend,
  pushd and workerd with all tagged and draining instances. Confirm every Python and Go writer runs the dedicated
  lease guard, older revisions have drained, and other operators are stopped.
  Refuse any extra, missing, stale or ambiguous writer. Freeze deployments
  until the attempt and independent verification end.
* Obtain the two original owner maps from the incident screen at 11:15 and
  13:15 UTC on 22 December 2026. Keep the 30 new and 207 previous entries in
  memory. Bind `Approval.snapshot` to `fingerprint(groups)`. Supply exactly 65
  approved (UID, epoch) pairs in `Approval.allowed` in immutable order. First
  come 31 previous owners with 110 to 4,002 receipts, then 29 previous and
  five new owners with 0 to 100. Exclude the protected and personal owners.
  The 02:38 UTC snapshot on 23 December proves membership and group
  ranges only. Approve `roster(snapshot, allowed)` as `Evidence.approved_roster`.
  Permanently exclude the one erased owner in the first 31, bound to both
  `Approval.excluded` and `Evidence.excluded`. Never inspect that owner,
  recreate a record, count them as confirmed or replace their roster slot.
  Stop on any pending SQL purge, or one queued, fenced or completed since
  02:38 UTC, at each read, including recovery.
* In a separate UTC preflight cycle before selection, freeze new committed
  counts from primary for the other 64 owners in roster order. Keep a
  single null at the erased slot in `Evidence.frozen_counts`. Authenticate
  `receipt_pin(approved_roster, screened_at, frozen_counts, excluded)`
  as both `Approval.counts_pin` and `Evidence.approved_counts_pin` for
  every wave and recovery. The separate screen must finish strictly before
  `Approval.selected_at`, both in UTC epoch seconds. Set `Approval.count` to
  the selected owner's pinned count. Never
  recompute an approval from a fresh observation or move an owner between
  groups to make the counts agree.
* Obtain one private, non-pooled psycopg3 connection to the verified workerd
  primary, autocommit and read-only by default. Verify the database identity,
  primary, schema and TLS independently. Restrict its authorization to the
  selected owner, metadata, writer locks and that owner's
  `session_engine_seals` watermark. PostgreSQL row locks require READ WRITE
  transactions and can require update privileges. Do not grant general
  table updates to meet this condition. Require a reviewed constrained
  execution boundary before use. Never copy a runtime DSN or use the erase
  role. Restrict Firestore writes to this owner's handback fields and new
  receipt rows. This code provisions no identity or access.
* Supply the authenticated production Firestore store on `omi-uc1`. The
  transaction must see the live account, deletion marker, consent, privacy
  generation and ramp revision 92 locked by lead at zero. No audio, device
  filenames, transcript, billing, allowances, customer holds or plan changes.

## Controller contract

Call `scripts.go_handback_job.execute(store, conn, host, approval, groups)`
once on the main thread. No CLI accepts arbitrary owner IDs or grants.
The host must implement these operations, with no network retries.

* `inventory()` returns authenticated `Evidence` no older than 30 seconds,
  including writer digests, protected exclusions, revocation status, the
  separately approved roster and the set confirmed by independent readback
  and replay. The task checks the actual metadata identity and native Job
  environment. A caller-supplied inventory alone cannot establish authority.
* `idle_generation(approval, tx)` must read the complete activity marker for
  the selected owner in the supplied Firestore transaction. Return a
  nonnegative generation that changes on every new recording or upload,
  or None for a currently busy owner. Missing, stale or partial coverage
  must raise. A process-local Listen registry cannot establish this.
* `writer_fence(approval, limit)` must provide a verified exclusive guard
  shared with every activity, account, privacy and receipt writer before
  parking and through the SQL commit. Call `held(approval, limit)` on the
  guard at each boundary. It must guarantee exclusion until context exit,
  including loss of the client's response. Require a verified PESSIMISTIC
  database. The service holds a one-attempt read-write Firestore transaction
  over the owner, authority, activity and approved ledger reads across the
  SQL seal. Never substitute a read-only snapshot or a process-local mutex.
  A real shared fence and complete activity coverage are activation blockers.
* `claim_once(approval, backup)` atomically compares and consumes the exact
  approved attempt, reserving the sole active slot and durably storing the
  private preimage. It returns literal true only for the first success.
  `read_backup(attempt)` must independently return those exact bytes. This
  encrypted incident record contains only the owner key, epoch, engine,
  prior attempt, seal, cursor, original receipt triples, existing ledger
  keys, exact lease proof, token and deadline, counts pin, SQL row digest,
  status counts and privacy/activity generations. Scope it to the
  approved operators, enforce erasure and expiry, and never print it.
* `fresh_reader()` opens a new verified primary session. Between sessions
  the durable active slot still excludes other attempts. After comparing
  the seal, chunk status counts and every receipt against Firestore,
  `mark_verified_once(approval, proof)` records the result atomically.
  It must not authorize any other owner. Require independent replay,
  no new errors and separate approval before each wave. Start with one
  of the eligible 30, then five, then the remaining 24, then the 34. Only one
  owner can run at a time. Remove temporary access when finished.

## Failure and recovery

`deferred` means a busy owner before any change. Screen again later.
`verified` requires independent readback. Every other outcome, timeout,
missing response or process exit stops the entire queue. Alert the incident
operator with counts only. Check the private active slot before any restart.

The first Firestore mutation parks the exact epoch at `to_python` and takes
a non-renewable lease ending at the approved deadline within 15 minutes. A lost reply may follow a committed park.
**The first forward-only SQL change is the commit of the dedicated seal.**
Never lower the watermark, reopen a prior epoch, delete a receipt, reset
the cursor, clear a lease manually or change any chunk. SQL and Firestore
cannot commit atomically. Each bounded Firestore change takes place while
workerd writer locks are held. Release to Python at epoch + 1 requires
comparison of every receipt and a final empty page. A committed release
is also forward-only.

After interruption, compare the private preimage to both stores. If still
parked, the ordinary route remains fenced even with no cursor. Only a new
explicitly audited recovery after lease expiry and termination of the old
process may claim a new attempt. Set `prior` to the previous attempt and
`reclaim_after` to the exact observed cursor or the empty string before
page one. Recheck the original approval, generation, full SQL evidence and
imported ledger prefix. Each check reads every ID from the approved SQL
manifest with a field mask. Only the original existing IDs plus the exact
committed prefix may exist. Compare the PID-independent SQL version digest
across attempts and independent sessions. A second binding also enforces
same-session continuity during SQL work. A changed cancellation, activity generation,
missing receipt, competing writer or expired approval stops recovery.
If Python is already at the next epoch, independently reconcile the final
ledger and SQL readback. Never repeat the transfer to recover a lost reply.
Keep the guard deployed until every interrupted attempt is reconciled.
