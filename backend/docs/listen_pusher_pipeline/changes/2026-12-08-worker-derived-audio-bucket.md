# Production batch worker derived audio bucket

Production Helm values pin `BUCKET_AUDIO_DERIVED` for both the primary batch worker and its T4
fallback. This allows the worker to open existing regional chunk references. The pin changes the
worker's read configuration. Release owns the regional chunk write ramp.

The [worker chart test](../../../tests/unit/test_batch_pipeline_chart.py) checks the rendered
bucket on both deployments.
