# Hosted app delivery checks

A send can wait in the outbound queue. Python checks delivery again inside the slot,
just before posting to a hosted app. [Durable fanout](../conversation-lifecycle.md#21-durable-finalization-ownership)
uses a fresh read for each destination and keeps its existing retry budget. Live audio and
transcript sends use the same generation-fenced cache as live developer webhooks.
A refusal or an unavailable check releases the circuit breaker probe without changing app health.

The Python change uses no new flag or payload fields. Deploy the sender and scrape
configuration together. Keep routing on Python. The pushd chart and binary refuse live
developer webhooks until that adapter supports per-POST checks. Shadow and mirror stay available.

The GMP counter measures checks, including retries and checks before queueing a reference.
For the share unavailable over 24 hours across all senders, query the GMP datasource.

```promql
sum(increase(omi_webhook_delivery_checks_total{result="unavailable"}[24h]))
/
sum(increase(omi_webhook_delivery_checks_total[24h]))
```

[Send tests](../../../tests/unit/test_hosted_app_delivery.py) cover slot waits and replay.
[Scrape tests](../../../tests/unit/test_attach_cloud_run_gmp_sidecar.py) check the Cloud Run and Pusher filters.
