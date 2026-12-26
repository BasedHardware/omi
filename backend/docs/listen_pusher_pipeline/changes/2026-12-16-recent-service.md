# RECENT service under continuous FRESH load

A full FRESH ring could consume every slot before an eligible RECENT upload
or a due retry reached compute admission. A refusal without a decision makes
the retry ineligible for protected discovery. It still needs ordinary service.

After 32 consecutive FRESH leases, the Python scheduler offers one unreserved
slot when the pool permits backfill. The turn follows the active policy.

- With [idle-only DEEP](./2026-12-16-fresh-ambient.md), only RECENT may take
  the turn, even when protected sharing is configured. A promoted fresh
  capture keeps FRESH on retry. Ambient work admitted more than 15 minutes
  late remains idle-only.
- Outside idle-only mode, [protected share](../batch-pipeline.md#protected-capture-share)
  uses its existing percentage, discovery budget and residual RECENT/DEEP
  rotation. With both policies off, strict FRESH preference remains.

A miss returns capacity to normal selection in the same pull. Skipping the
FRESH check cannot establish idleness for DEEP or BACKLOG. Owner credit,
privacy checks, duplicate rejection and per-lease admission still apply.
Serving retains the scheduler across small pulls in either active mode.
Concurrent lanes share the count but may have overlapping claims. A restart
resets it. The bound covers opportunities and gives no per-job deadline.

The synthetic pump tests in `tests/unit/test_batch_pipeline_protected_share.py`
exercise later arrivals and re-admission after deferral. Watch FRESH wait and
RECENT/DEEP lease rates on rollout. Revert this scheduling change to restore
strict FRESH preference without changing ambient policy or rewriting queues.
