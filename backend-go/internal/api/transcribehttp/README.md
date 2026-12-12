# Speech profile HTTP

This unit stays dark. See [the design](../../../docs/ports/transcribehttp/DESIGN.md).

| Rule | Tests |
| --- | --- |
| Six tenant routes and their effects | `TestRoutes`, `TestScope` |
| Absence, signed URLs, duration and TTL | `TestReads`, `TestCacheCommands` |
| File bounds, validation and write order | `TestMultipart`, `TestPartLimit`, `TestValidation`, `TestUpload` |
| Owner and person deletion, generation and pooling | `TestDelete`, `TestPooledDelete`, `TestDismissedAndMissing`, `TestRetractBase`, `TestEmbeddingPool` |
