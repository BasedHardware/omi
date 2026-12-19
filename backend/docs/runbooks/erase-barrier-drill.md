# Erase-barrier synthetic drill (Go queue erase)

Run this before the Python erase barrier is armed (`go_queue_erase_required: true`)
and before Arm is published. It proves three things on a disposable tenant:

1. the private listener authenticates the executor identity over TLS and returns a
   receipt;
2. wipe start is refused until a committed receipt for the current generation
   exists, including when the worker route is unavailable;
3. the inverse replay and the Postgres recovery route both leave a receipt bound to
   the verified writer pin.

The harness is `backend/scripts/erase_barrier_drill.py`. It is an operator tool. It
never changes a serving flag, never runs as part of the executor, and refuses any
tenant that is not `erase-drill-*`.

## Preconditions

- Release approved the tenant and the drill window; Release records both on
  SCA-3883.
- The uid is virgin: no Firebase Auth user, no `users/{uid}` document, no billing.
  Platform/W1 reserve the uid and, to prove the purge, seed one queue row set in the
  workerd writer schema. They post the uid, row counts and the read-only queue receipt
  on SCA-3551 before the run. Do not pre-create an Auth user: preflight would fail
  (cleanup removes one if someone does).
- The drill job has read access to Stripe. Preflight needs it to search app
  subscriptions; without a key it fails closed rather than reporting "no billing".
- The verified writer pin is in hand (`public`,
  `bc63e993453db16f561636213492641441614cc3334787ceca1c2d2bad530cda` as of the
  Dec 4 receipt). Re-derive it if the writer failed over, its address changed or the
  queue was recreated.
- The listener is live and Release verified the executor identity and both
  `omi-uc1` selectors (`WORKERD_ERASE_*` in the `prod` environment, the
  `prod-omi-workerd-erase` Service and its certificate).
- The drill job carries the four activation values as **job-level** bindings, not
  service-level ones:

```text
GO_QUEUE_ERASE_URL=https://workerd-erase.internal.omi.me/internal/v1/tenant-erase
GO_QUEUE_ERASE_AUDIENCE=https://workerd-erase.internal.omi.me
GO_QUEUE_ERASE_RECOVERY_DATABASE_URL=<secret version 2>
GO_QUEUE_ERASE_RECOVERY_SCHEMA=public
GO_QUEUE_ERASE_RECOVERY_QUEUE_ID=<verified pin>   # recovery phases only
GO_QUEUE_ERASE_REQUIRED=false
ERASE_DRILL_APPROVED=1
ERASE_DRILL_TENANT=erase-drill-20261209-a
```

The harness exits `2` if `GO_QUEUE_ERASE_REQUIRED=true`, if the uid is outside the
`erase-drill-*` space, or if `ERASE_DRILL_APPROVED` is not `1`.

## Step 0 — preflight (read-only)

```bash
python -m scripts.erase_barrier_drill preflight --tenant erase-drill-20261209-a
```

Expected: `"clean": true` and every check absent — `deletion_marker`, `auth_user`,
`user_document`, `conversations_documents`, `action_items_documents`,
`screen_activity_documents`, `stripe_credentials`, `stripe_customer`,
`stored_subscription`, `billable_subscriptions`, `paypal`, `play_purchase`. An unreadable
read, or a missing Stripe key, is a failure, not a pass. Evidence is presence-only:
the harness never prints a customer id, subscription id, PayPal email or URL.
`queue_rows` reports `unverified`; attach W1's queue receipt for `tenants`, `jobs` and
`erasure` = 0/0/0.

Stop if anything is non-zero. Never wipe a tenant that already held data or billing.
A marker the harness does not own is also a failure: the harness refuses it and never
adopts or overwrites a real deletion marker.

## Step 1 — route

```bash
python -m scripts.erase_barrier_drill drill --tenant erase-drill-20261209-a --phase route
```

Expected: `ok: true`, marker `go_queue_erase_receipt_at` then
`go_queue_erase_wipe_started_at` present with `wipe >= receipt`, `path: workerd`,
gate `completed`.

## Step 2 — fenced

```bash
python -m scripts.erase_barrier_drill drill --tenant erase-drill-20261209-a --phase fenced
```

The harness makes the worker route fail before any erase and leaves the recovery pin
unset, so neither route can satisfy the barrier. Expected: `ok: true`, marker
`go_queue_erase_armed_at` present, no receipt, no wipe start,
`wipe_status: running`, `go_queue_erase_claim_expires_at` live, gate preserved
(`running`), plus `assert_wipe_refused` proving `record(..., 'wipe')` refuses with
`receipt missing`.

The synthetic generation never writes `wipe_running_at`. The serving reconciler only
reclaims a running marker whose `wipe_running_at` is stale, so the generation stays
out of automatic reconciliation while it waits. Run the inverse within 15 minutes
anyway, so the generation never matures into `overdue_pending` in the SLI and pages
the deletion owner.

## Step 3 — inverse (same generation)

```bash
python -m scripts.erase_barrier_drill drill --tenant erase-drill-20261209-a --phase inverse
```

No fault; the same `wipe_job_id` is replayed with a fresh claim. Expected: receipt
with `path: workerd`, then wipe start, gate `completed`. This is the recovery check:
the generation that was fenced can finish once the route returns.

## Step 4 — recovery route (verified pin)

```bash
python -m scripts.erase_barrier_drill drill --tenant erase-drill-20261209-a \
  --phase recovery --pin "$GO_QUEUE_ERASE_RECOVERY_QUEUE_ID"
```

The harness loses the acknowledgement after the listener committed the erase, so the
barrier must fall back to Postgres. Expected: `path: postgres`,
`go_queue_erase_recovery_queue_id` equal to the verified pin, then wipe start.

## Step 5 — wrong pin (fail-closed)

```bash
python -m scripts.erase_barrier_drill drill --tenant erase-drill-20261209-a --phase wrong-pin
```

The harness substitutes a well-formed but different pin. Expected: `ok: true`,
`worker_committed: true`, recovery rejected with the pin-mismatch message
(`does not match the intended queue`), no receipt, no wipe start, and the marker still
fenced. Any other rejection, or an unavailable recovery route, fails the phase: a
generic failure is not proof that the pin is enforced. A receipt here means the pin is
not enforced — stop and do not arm.

## Cleanup

1. Capture `verify` output for the phase, then run the harness cleanup:

```bash
python -m scripts.erase_barrier_drill cleanup --tenant erase-drill-20261209-a --confirm
```

It refuses any marker the harness does not own. It checks user subcollections
**before** settling or deleting anything: if unexplained data exists, it refuses with
the fences still in place. Only then does it settle a preserved gate, delete the
drill-owned marker and gate, and delete the auth user and an empty user document. It
prints the queue SQL below; it does not write to the writer.

2. W1/Platform removes the queue rows and the erasure marker, then re-runs the counts:

```sql
DELETE FROM public.queue_tenants WHERE uid = :tenant;  -- cascades lanes and jobs
DELETE FROM public.queue_erasure
 WHERE tenant_hash = (SELECT sha256(erasure_salt || convert_to(:tenant, 'UTF8'))
                        FROM public.queue_settings);
```

3. Remove the drill job and its job-level bindings. Leave the four activation secrets
   and the listener as they are; arming uses them next. The account-authority writer
   records privacy rows for the uid while the generation exists; they are inert once
   the marker and gate are gone and cleanup does not delete them.

4. Post-cleanup readback on SCA-3883/SCA-3551: preflight clean again, queue counts
   0/0/0, `read_go_queue_erase_sli` does not count the drill marker (it is gone), and
   no drill job remains.

## Stop conditions

- Any assertion fails, or `verify` shows a receipt without an ordered wipe start.
- The preflight is not clean or billing is unreadable.
- The verified pin is stale (writer failover, address change, queue recreation).
- The drill would have to change a serving runtime, the service-level overlay or
  `GO_QUEUE_ERASE_REQUIRED` on a serving revision.

In every case: run cleanup, attach the evidence, and leave Arm unpublished. Arm
follows Release's older-wipe drainage check, not the drill alone.

## Evidence to attach

Per phase: the `drill_result` JSON (or `drill_verify` for a readback), the marker
snapshot, the gate state, the queue counts before and after, and the harness commit
SHA. Reviewers read the fence proof first.
