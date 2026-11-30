# Defer fenced smart-merge survivor vector writes

If the account's destructive-operation gate, an active legal hold, or unavailable
hold authority stops the survivor vector write, enrichment releases the refresh
lease and schedules a new wake in two minutes. Both the enrichment endpoint and
the conversation-finalization compatibility endpoint acknowledge the deferred
delivery after re-arming the outbox. The next delivery reuses the saved processing
checkpoint and retries the vector through the existing write fence.

`omi_conversation_smart_merge_refresh_total` records these refusals as `deferred`.
Other vector errors still count as `failed`. The change needs no rollout flag and
can be reverted with the PR.

See the [smart-merge lifecycle contract](../../listen_pusher_pipeline.mdx#same-occasion-folding-across-a-silence-split-smart-merge).
The regression in `tests/unit/test_enrichment_route.py` covers both task bindings
and verifies that the deferred delivery writes the vector once after the fence clears.
