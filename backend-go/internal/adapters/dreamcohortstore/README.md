# Dream metadata store

TestControlExpiryAndDeletionFence checks the process-wide ten-second control
cache and the independent owner deletion check on the write. A failed control
refresh keeps the last known decision, initially disabled. Cold refresh uses
one global lookup. The write transaction reads the owner marker separately.
