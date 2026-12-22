## One-replica batch Parakeet qualification

The [canary contract](../batch-pipeline.md#batch-parakeet-canary) replaces
the retired #28965 capacity accounting. The opt-in render reserves one L4,
uses the same image as controls and retains the alpha 0.8, 128-tree owner
cache. No owner is enrolled by this change. The gate measures timed 16 kHz
model input and GPU seconds together. Its worker cutoff survives pod restarts.
