# Targetless WAL replay

[Batch admission](../batch-pipeline.md) resolves a lost response from the shared SQL
receipt before decoding. Deploy the private workerd lookup first, then backend-sync.
The apid upload wave starts at zero. Keep the lookup available on rollback while
backend-sync uses it. See [#28956](https://github.com/BasedHardware/omi/pull/28956).
