# MCP key adapter

| Contract | Test |
| --- | --- |
| Auth does read-only lookup, exposes the hash and returns non-nil scopes | `TestAuthentication` |
| Unknown revocation state fails closed | `TestRevocationCheckpoints` |
| A fresh key update writes only its timestamp, and fills only from the current matching document | `TestFirestoreTouchAndRedisCache` |
| The Lua fill honors a concurrent revocation marker | `TestRedisRevocationWinsFill` |
| Stored user and app identity checks, empty cache entries and UTF-8 decoding | `TestStoredIdentityFields`, `TestRedisContextDecoding` |
| Fenced reads, live offsets and 501-row list and sync lookahead | `TestFencedReadPorts`, `TestFullPageLookahead` |
