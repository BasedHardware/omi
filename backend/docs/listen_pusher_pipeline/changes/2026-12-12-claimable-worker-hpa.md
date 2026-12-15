# Opt-in worker HPA queue signal

The [worker capacity contract](../../batch-pipeline-worker.md) now keeps
a bounded census across capacity refreshes and accounts for net growth by
priority. The adapter rejects partial samples and checks both clocks. The
worker chart still selects admissible units by default. Install and validate
the adapter before switching the queue metric. Eligibility checks, compute
authorization and dispatch are unchanged.

The [capacity replay](../../../tests/unit/test_batch_pipeline_hpa_capacity_replay.py)
covers privacy-blocked demand, bursts and an unavailable queue signal.
