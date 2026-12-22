# GPU worker startup without a manifest key

The frame reader loads encryption only when reading an encrypted manifest.
GPU workers can import the batch pipeline without ENCRYPTION_SECRET. Encrypted
reads still require the same key. No flag or deployment configuration changes.

Covered by [the cold import test](../../../tests/unit/test_batch_pipeline_secretless_import.py)
and [manifest reuse tests](../../../tests/unit/test_raw_live_gapped_packs.py).
