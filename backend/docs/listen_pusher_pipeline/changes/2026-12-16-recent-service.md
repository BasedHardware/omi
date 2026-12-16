# RECENT service under continuous FRESH load

A deferred phone upload loses its first-wait promotion. A refusal without a decision
also excludes it from protected discovery, so it needs ordinary service to reach
admission again. Previously a full FRESH ring could take every slot before either
kind of service ran.

With [protected share](../batch-pipeline.md#protected-capture-share) enabled,
the scheduler offers a turn after one maximum batch of FRESH leases. This costs at
most one slot per 33 leases under sustained load on a single lane. The turn uses the
same protected percentage, residual rotation, owner credit, discovery budget and
privacy checks. It cannot spend reserved FRESH slots or draw from idle BACKLOG.
Empty turns return to normal selection immediately. Concurrent pulls share the
counter, so in-flight claims may overlap. A restart resets the counter. The
bound applies to opportunities and gives no per-job deadline.
Lease admission, retry delays and duplicate checks are unchanged.

The worker rollout changes scheduling only where protection is already on. Reverting
the scheduler change restores strict FRESH preference without changing the share
setting or rewriting queues. Compare FRESH wait and RECENT/DEEP lease rates during
rollout. The pump regression in `tests/unit/test_batch_pipeline_protected_share.py`
covers both later eligible work and admission of a due retry under sustained load.
