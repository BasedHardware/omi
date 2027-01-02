# Live developer webhook retries

Live audio and transcript delivery now makes one attempt per chunk or transcript batch so retry delays do not hold up later events. Failed attempts still run the fresh account check before queueing. Button events retain the configured retry schedule. This ships with the Python backend without a new flag.

See [delivery tests](../../../tests/unit/test_async_webhooks.py) and [account checks](../../../tests/unit/test_webhook_delivery_pinning.py).
