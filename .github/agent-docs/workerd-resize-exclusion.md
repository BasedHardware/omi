# Serialize workerd changes and database resizing

**Design for review only.** No release workflow, permission or database changes are part of this proposal. Keep the existing checks for uninstalled images until all mutation paths enforce the protocol and reviewers approve the change.

## Boundary

A build publishes an immutable image and takes no lock. Installation, migration, rollback and database resizing all need the same exclusive admission record per environment and database. This includes retries, manual entry points and recovery tooling. The image digest, target, action, approved inputs and unique request ID are immutable for one request. A new attempt gets a new ID. Deduplicate client retries by request ID.

Keep the existing workflow concurrency groups. They cannot protect an operation that outlives its runner or arbitrate with a local command. Before enabling this design, inventory every writer and require a single admission service to submit mutations. Runners must have no direct write path. Use a transactional store independent of the database being resized and server time. Neither storage nor the submitter is provisioned here.

## Ownership and recovery

1. In one serializable transaction, acquire an idle record for the approved request. Persist the authenticated owner, immutable request, monotonically increasing generation and expiry. Propose a 90-second lease renewed every 30 seconds. A renewal must match owner and generation and arrive before expiry. Use server time for both checks.
2. Immediately before submission, the sole sender conditionally records a durable intent under the unexpired generation. Reject a stale sender, duplicate intent or pending emergency. Only the winner may submit. Record the remote operation ID against that intent. Never resubmit on a timeout. A lease that expires **before** intent can be replaced atomically. After intent, expiry only transfers observation duties.
3. A separate reconciler continues on client exit. Match the target, generation and durable request to authoritative status. For a resize require a terminal provider operation and verified instance state. For migration require a terminal Job and all relevant schema receipts. For install or rollback require the completed rollout, observed generation, intended digest and ready replicas. Include any preceding migration in the same protected operation. Partial success is a failure until reconciled. A failed operation needs evidence of a stable resulting state and no remaining mutation, even when it wrote some receipts.
4. Release by compare-and-set on generation and operation only after the sender can issue no more writes and all remote work has reached a verified terminal state. Preserve the audit record. An expired lease, missing operation ID, lost acknowledgement, absent job, cancelled runner or stale observation cannot prove completion. Block and page the release operator immediately. If a send is ambiguous, fence the old sender and account for the in-flight request with the provider before clearing it. If that cannot be proved, stay closed.

## Urgent rollback

The incident commander authorizes a specific rollback request and target digest. The release operator verifies schema compatibility and records the priority reservation through the same authority. Runners cannot self-assign priority. Block new ordinary grants and prevent an unsubmitted holder from dispatching or renewing. It must yield or expire within one lease. Preserve an existing priority reservation across reconciliation and reject a second reservation. Only the designated rollback can take the next grant.

For an operation already submitted, page the on-call operator immediately and reconcile continuously. Use provider cancellation only if supported and separately authorized. Verify its terminal outcome before rollback. Escalate to the incident commander if progress is unknown after one renewal period. Never force expiry to overlap writes. Priority removes queue delay, but cannot bound the remaining duration of a non-cancellable operation.

## Evidence required before adoption

Run the offline model with `python3 scripts/experiments/test_workerd_resize_lock_model.py`. Independent SQLite connections exercise both orders, a simultaneous start, expiry before and after dispatch, missing acknowledgements, stale completion, priority and build exclusion. The generation stands in for the immutable request and the server is a fixture. The model cannot prove real provider fencing, clock behavior, cancellation, identity enforcement or readiness.

Before any production proposal, verify those properties in an isolated environment, including a sender stalled between intent and submission, a reconciler restart, an expired owner returning after a new grant, and an operation that succeeds after client loss. Demonstrate that every writer is covered and that a failed deployment can reach a safe rollback state. Require separate release and security review. No workflow change is authorized by this document.
