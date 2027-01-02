# Live developer webhook retries

Live audio and transcript delivery now uses a single bounded retry (`<= 0.25s`, capped from the configured schedule) instead of the `(1s, 5s, 30s)` backoff ladder, so transient blips still recover while avoiding multi-second stalls under the per-uid audio lock. Audio batches stop on the first failed chunk instead of hammering remaining chunks while holding the per-uid lock. Failed attempts still run the fresh account check before queueing. Button events retain the configured retry schedule. This ships with the Python backend without a new flag.

See [delivery tests](../../../tests/unit/test_async_webhooks.py) and [account checks](../../../tests/unit/test_webhook_delivery_pinning.py).
