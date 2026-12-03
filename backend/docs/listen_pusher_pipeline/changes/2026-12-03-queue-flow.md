# Durable queue flow and receipt retention

SCA-6639 adds bounded admissions, completions, unproductive visits, parks and
releases at durable state transitions. A common alert template checks drain,
growth, waste and missing telemetry. The [census runbook](../../runbooks/batch-stuck-census.md)
identifies the recording and alerting surfaces. Account erasure and staged
transcript loss retain individual deadlines.

SCA-6638 stamps Firestore Timestamp expiries when work becomes terminal. The
provider outbox keeps 14 days, finalization keeps 90, enrichment receipts keep
30, and delivered memory events keep 7. Activation of TTL policies belongs to
the separate infrastructure rollout. Unresolved empty-output blocks retain
their recovery guard.
