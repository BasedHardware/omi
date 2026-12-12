# Preserve the December 12 GPU worker rollback

The [worker chart](../batch-pipeline.md#batch-worker-mps-clients) restores
depth 3 and a 6–12 HPA range after the depth 4 and 24-worker trial. The T4
fallback retains its own process count and depth. The optional allocator
setting stays unset in production. Clear it after a qualification run to
restore the PyTorch default.

Offline render, rollback preview and HPA replay tests cover the committed
settings. A render establishes no live capacity or performance result.
