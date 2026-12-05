## Finalization app webhook retry boundary

`ExternalIntegrationFanoutError` is reserved for retryable HTTP responses, request transport errors, and an open circuit. Local transport configuration and unexpected processing errors remain deterministic and are not converted into deliveries that the terminal attempt may drop.

The retry budget, webhook-health policy, and app payload are unchanged. No feature flag is added; reverting this change restores the prior exception classification.

Evidence: [fanout classification tests](../../../tests/unit/test_async_app_integrations.py) and [finalization attempt tests](../../../tests/unit/test_listen_finalization_cloud_tasks.py). This updates the processing failure classification immediately before [§8 of the listen/pusher pipeline contract](../listen_pusher_pipeline.mdx#8-websocket-task-supervision).
