## Memory reuse coverage and accounting

This adds observation only to [memory reuse](../conversation-lifecycle.md#memory-call-reuse).
No shadow requests, changes to the reuse switch, checkpoint versions, retry policy or tiers.
Revert the code and collector changes together to remove the instrumentation. Old ledger rows
remain readable. Missing evidence stays unknown.

### Check a rollout offline

Release should first verify the serving images and effective collector blobs, including
the backfill revision's `cloud_run_gmp_sync.yaml`. All four profiles now retain service
and revision metadata. Check old, canary and draining instances independently. A mixed
rollout with a worker still on an unlabelled profile cannot pass.

Use one service and region per export. Use a GMP **instant** query returning a raw
range vector, with the evaluation time at the end of the window plus three minutes.
For a one-hour window the following includes three minutes of padding on both sides.
Use bounded chunks for long windows. Do not use a stepped query, rates or fill-forward.

```promql
{project_id="based-hardware",location="us-central1",cluster="__run__",job="omi-cloud-run-application-metrics",namespace="backend-sync-backfill",__name__=~"up|omi_memory_model_(calls_skipped|reuse_decisions)_total"}[66m]
```

Save the full response as `matrix.json`. Build `inventory.json` independently of GMP.
Use UTC minute starts in epoch seconds. For every minute include every routed or draining
revision from Release traffic and instance history, including old revisions still live.
Use explicit Cloud Run `run.googleapis.com/container/instance_count` readings summed
across states per revision for that minute. Leave absent, partial or ambiguous readings
null. Never infer the revision roster from the count series alone. If the roster is
uncertain omit the minute. Example for a split with one missing reading follows.

```json
{
  "service": "backend-sync-backfill",
  "revisions": {"1800000000": ["blue", "green"]},
  "counts": {"1800000000": {"blue": 0, "green": null}}
}
```

Run from the locked backend environment. Repeat for backend, backend-sync and
backend-integration with their own exports.

```sh
python -m evals.memory_accuracy.reuse_coverage matrix.json inventory.json backend-sync-backfill 1800000000 60
```

Exit 1 means unknown minutes. Only explicit all-revision zero counts with no conflicting
samples qualify as verified idle. For active minutes the count must match workers covered
by adjacent scrapes per revision. Each scrape needs up=1 and **all 3 skip and 19 decision**
series on that instance at that timestamp. The checker allows 15 seconds of jitter around
120 seconds. Singletons, resets, partial scrapes and missing counts cannot establish coverage.
Short-lived processes and the time before a first scrape or after a last scrape remain
limitations. Check actual requests and collector errors separately. Compare the
[decision denominators](2026-12-19-memory-reuse-readback.md) and skips only over covered
intervals. Only L1 `compatible_reuse` measures the incremental checkpoint correction.

### Join receipts offline

Use restricted exports for one verified deployment window. Keep the JSON after
`event=memory_reuse_unit` in application logs as one record per line. The random unit
UUID detects duplicate log delivery. Each gateway payload carries a fresh UUID in the
existing `X-Omi-Request-Id` header, distinct from idempotency keys. Join on this
request ID, including **every** matching invocation and attempt through final retry
and ledger ingestion. Do not export raw user documents, content, user identifiers or
provider request bodies. Keep the join keys inside the restricted analysis environment.
Share aggregates only. No new metric labels.

Project these fields from the existing gateway attempt ledger into JSONL.

```text
request_id invocation_id attempt_id caller payer lane_id configured_model traffic_type
retry_ordinal fallback_reason outcome usage_status uncached_input_tokens cached_input_tokens
cache_write_tokens output_tokens cost_status estimated_cost_micro_usd rate_card_id
invocation_attempts flex_fallback billable_usage_complete
```

The last three fields are added on memory attempts in the existing write. Verify the
gateway rollout too. Earlier rows lack evidence for tail loss and same-route Standard
fallback. The checker rejects duplicate keys, cross-lane matches and missing ordinals.

```sh
python -m evals.memory_accuracy.reuse_accounting units.jsonl attempts.jsonl
ENCRYPTION_SECRET=$(openssl rand -hex 32) python -m evals.memory_accuracy.call_reuse
```

The first report groups by switch, lane, decision cohort and outcome, with separate
model, tier and rate-card totals. Failed operations stay in the numerator. Divide total
attempts, input buckets plus output and estimated micro-USD by completed units of the
same cohort only after resolving gaps. Never add reasoning twice. Retry ordinals above
one and fallback attempts can overlap. Their costs are subsets of total cost. Additional
invocations count repeated gateway dispatches for the same request. L2 split recovery
uses separate requests within one batch. Unpriced or incomplete attempts, missing links,
excluded payers and incomplete operations make the report exit nonzero. Reported subtotals
cannot price the missing portion.

- L1 counts one checkpoint decision. A hit reuses a prior result. A new extraction needs
  a successful fenced checkpoint after replacement. A caught extraction failure or all
  quotes failing grounding can leave the outcome unverified.
- Profile counts a nonempty synthesis, including stage one and any merge. A subsequent
  write or concurrent user edit is outside this receipt.
- L2 counts one completion per settled batch. `no_call_units` requires an explicit
  review plan for every loaded item (restricted or individually over budget) and
  zero dispatches. A mixed batch still needs request links for each model call,
  even when every outcome is review. `planned_no_call_reviews` counts planned items.
  `reviews` and `committed` count successful writes, including partial writes on
  failed batches. Failed batches contribute no completions and fail the check.

The second command pairs the same synthetic fixtures under both switch values, including
unchanged notes routes as controls. Its default-tier scripted usage has no provider framing,
hidden reasoning or real billing. It checks output equality, ownership, evidence, sensitivity
and route decisions. Production never reruns an input to manufacture a control. Log loss,
wholly missing invocations, direct calls, cross-job retries, downstream spend, final visibility,
blinded quality and vendor reconciliation still need independent evidence. Reconcile unit
decision totals against both counter families before crediting any savings.
