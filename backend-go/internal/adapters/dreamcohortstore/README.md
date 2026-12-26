# Dream metadata store

TestControlExpiryAndDeletionFence checks the process-wide ten-second control
cache and the independent owner deletion check on the write. A failed control
refresh keeps the last known decision, initially disabled. Cold refresh uses
a fenced read, so it adds one marker read to Python's control lookup.
