# MCP credential and integration store

Each request binds a tenant, clock value, fenced transaction and Redis operations.

| Rule | Test |
| --- | --- |
| Provider state expires and belongs to one provider | TestStateExpiryAndMismatch |
| Grants and tokens expire independently | TestGrantAndTokenExpiry |
| Replay handling respects its time bounds | TestReplayBounds |
| Refresh cannot expand scopes | TestNarrowedScopes |
| Legacy keys expose only public metadata | TestLegacyKeyProjection |
