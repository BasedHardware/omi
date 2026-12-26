# User tail HTTP

`TestPolicies` checks all routes against manifest policies and mounts the unit in the test shell. The adapter suite checks HTTP behavior against real local stores. See the route ledger in docs/ports/userstail/DESIGN.md.
 `TestSubscriptionLimits` distinguishes closed quotas from unlimited access.

The generated boundary-evidence clients have no call sites. Retire the Python intake route and its generated bindings together.

## Local fixture unit

The full-mode dev-harness unit needs the loopback Firestore emulator and
OMI_ENV_STAGE set to local or offline. The daily-summary fixture replaces a
single day through the tenant fence. Chat-first reads the isolated identities
from `$OMI_HARNESS_STATE_ROOT/manifests/canonical-auth-uids.json`. Preparation
resets the local proactive rows and advances the fixture revision. A clock
advance makes pending first-generation deferrals due before returning the new
snapshot. The replay checks Firestore and Redis after the call, including the
capture markers, as well as the HTTP result. Keep the unit out of serving lists.
Generate the Python activity inventory with OMI_ENV_STAGE=local to include
the local-only router. Record and replay from backend-go with

```sh
(cd ../backend && ../backend-go/scripts/with-firestore.sh env PYTHONHASHSEED=0 PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit dev-harness --dir ../backend-go/cmd/apidreplay/testdata/dev-harness --jobs 3)
./scripts/with-redis.sh ./scripts/with-firestore.sh go test -race ./cmd/apidreplay -run '^TestDevHarness$'
```

## Deletion state machine at aa3c92098c6a (Python)

The owner routes use recovery authentication without ordinary activity or rate limiting.
Only status is served by account-reads. The task callbacks require Google OIDC with
the configured invoker and the respective audience. A malformed authenticated body
is acknowledged as dropped. The purge callback stays outside command wiring.

| Input or durable state | Fence and transition | Effects and recovery, in order |
| --- | --- | --- |
| Status | Read account_deletions/{uid}, held audio and backlog | Only pending_deletion exposes wipe_due_at. A read error returns 503. |
| Delete | Enforce access except erase_now in grace. Check legal hold. Persist or join intent before effects. | Enabled positive grace requested without erase_now sets pending_deletion, otherwise promote or claim pending. Feedback is best effort. Only the creator or dispatch claimant runs immediate steps. |
| Immediate steps | Cancel billing, revoke Firebase refresh tokens, remove credentials unless protected erase is required | Attempt all, propagate first failure. Grace records completion. Immediate dispatch failure leaves reconciliation owed. |
| Restore | Complete missing immediate steps first. Transaction requires pending_deletion, complete actions and a strictly future deadline. | Write cancelled and restore timestamps, reset grace failures, push privacy state. Billing stays cancelled. Conflict returns 409. Reconciler retries incomplete actions and dispatches due grace. |
| Wipe delivery | Resolve unique job, check evidence when supplied, acquire Redis run lock. Completed acknowledges, stale or ineligible drops, live running or locked retries. | Claim retrying, rechecking protected job, hold, stale running and grace eligibility. Cancellation retains lock until TTL. |
| Wipe running | Acquire account gate, read plugin preservation set, mark running. Renew lease and heartbeat, recheck gate and hold before storage pages. | Cancel billing, require committed Go queue erase when armed, delete VM, messaging, credentials, Firebase user, record auth deletion, remove caller IDs. |
| Derived then authoritative | Purge vectors, recordings and storage prefixes, speech duration and Redis, frame pixels and canonical derivatives. Required failure stops advancement. | Purge configured owner planes, lake content, Play records, Firestore user data including creator drafts with plugin holdbacks, conversation index, maintenance registry, then destroy lake keys. Persist completion. |
| Wipe failure | Preserve uncertain erase gate. Park holds or eligible billing failures, otherwise mark failed. | Retry 500 until final attempt acknowledges failed_final. Reconciliation can reclaim stale work. |
| Batch or accepted erasure | Resolve job by collection, check generation, delayed slot and active lease. Claim token for 300 s. Missing tombstone retires work and batch journal. | Finish checks generation and token. Re-arm rewinds obsolete batch progress while keeping journals. Late donor additions requeue accepted deletion. |
| Accepted erasure | Hold and projection fence before explicit memory deletion gate | Tombstone, prompt cache, memory retraction, action items and reminders, frames, conversation and evidence, vectors, then deferred cleanup including donor audio. Retry whole cascade. |
| Session audio | No lease. Check custody, claims, pending work, backfill, redirects and tombstones. | Under audio gate delete eligible chunks in order. Compare generation and ID list on commit. Keep passes due at arm +1 h and +24 h, then retire. |
| Batch traversal | Check hold and tombstone. Fresh sealed scans can share up to 16 members with per-member journals. Delayed sweeps can share an owner batch. | Re-list WAL generations. For prod then dev discover jobs/results, journal segments before advancing. Scan artifacts, projections, intakes, shadow jobs, coalescing rows, language decisions, then parked artifacts unless covered by union. |
| Binding and shadow | Short gated units recheck ownership. Resolve uncertain storage outcomes before proceeding. | Remove bindings last, retaining erased ordering records where needed, then clear journal entries. Reconcile Postgres against Firestore twice per namespace. Legacy runs require Go notices before completion. |
| Handoff | Checkpoint pages, renew leases. Run budget 1200 s plus 120 s finalization. | Checkpoint due immediately, peer busy 30 s, pending upload 240 s, held 3600 s, failure 600 s with delayed backoff. Failure returns 500. Only completed coverage removes the obligation. |
