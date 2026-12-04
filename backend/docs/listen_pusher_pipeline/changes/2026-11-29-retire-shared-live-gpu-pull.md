# Retire the shared-live GPU pull

Batch pulls now use the dedicated batch pool. The retirement removes
`BATCH_PIPELINE_SHARED_LIVE_ENABLED`, the worker `/gpu-idle` route, and the
`pool` field from the worker pull request.

Owner purge deletes retained PostgreSQL GPU reservations through the existing
mirror purge barrier and chunked reconciliation. Legacy Firestore rows remain.
