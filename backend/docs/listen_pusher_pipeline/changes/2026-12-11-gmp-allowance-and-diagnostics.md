# Allowance rollover readback and diagnostic export

The Cloud Run GMP profiles retain `omi_batch_allowance_generation_changes_total`
alongside the held-unit gauge. This makes the [rollover readback](../../runbooks/batch-allowance-parking.md#month-rollover-does-not-release-held-audio-sca-6157)
observable after deployment. No allowance, admission or release switch changes.

Listen and pusher export Firestore write attribution every 120 seconds in
production. Read-by-caller and caller overflow stay at 15 seconds for the
five-minute alert. GMP excludes the privacy session cycle histogram, ignored
STT deaths and inter-upload gap histogram. The production batch worker also
omits stage histogram buckets from GMP. Local Prometheus still scrapes the
original metrics, including the worker flight sum used by autoscaling.
Projection overlap registers stay in GMP for the discovery diagnostic.

The owner-chain summary and busy claim move to DEBUG. On Kubernetes, listen and
pusher suppress routine Uvicorn WebSocket accept, open and close INFO records.
Handshake failures, exceptions and warnings remain visible. No LB sampling changes.

After rollout, check the rollover counter, Firestore overflow alert and worker
autoscaler inputs before comparing billed samples and log volume. Roll back
by restoring the previous scrape configuration and application images.
