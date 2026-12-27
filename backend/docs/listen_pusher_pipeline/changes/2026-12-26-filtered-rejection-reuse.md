# L1 extraction after a rejection example is hidden

[Memory call reuse](../conversation-lifecycle.md#memory-call-reuse) still compares the exact
examples sent to the model. A deletion marker can change that input, even on a cache hit.
The prompt version stays at `l1-3`. Deployment schedules no work on existing conversations.

`omi_memory_l1_filtered_example_calls_total` counts dispatches after the existing guard
allows the call, before provider retries. It uses the checkpoint already read by L1.

- `confirmed` means the previous examples would have matched that checkpoint and the
  visible examples did not. The comparison includes the usual translation compatibility check.
- `unknown_cache` counts misses against an existing checkpoint when the cache had already
  omitted examples. Their text is unavailable for comparison. Other input changes can account
  for these calls, so keep them separate.

New conversations without a checkpoint and failed marker checks do not increment the counter.
Use the same interval's mean L1 cost to estimate spend. Provider retries, cache discounts and
the mix of models can make the billed amount differ. There is no new flag or database lookup.
