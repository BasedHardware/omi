# Chat writes

- Message reports and ratings respect ownership (`TestReport`, `TestRating`).
  Current session IDs take precedence over legacy IDs (`TestSessionID`).
- History clearing is paged and fenced (`TestPagedClear`, `TestDeletionFence`).
  A concurrent session deletion cannot resurrect it (`TestRaceWithSessionDelete`).
- Initial messages support replay (`TestInitialAndClear`). Media uses local
  provider doubles (`TestMedia`).
- Redis delivery checks share ownership and pending device calls
  (`TestShare`, `TestDevice`, `TestRedisDelivery`).
