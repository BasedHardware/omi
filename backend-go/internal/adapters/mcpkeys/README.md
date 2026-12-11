# MCP key adapter

| Contract | Test |
| --- | --- |
| Auth does read-only lookup, exposes the hash and returns non-nil scopes | `TestAuthentication` |
| Unknown revocation state fails closed | `TestRevocationCheckpoints` |
| A fresh key update writes only its timestamp, and fills only from the current matching document | `TestFirestoreTouchAndRedisCache` |
| The Lua fill honors a concurrent revocation marker | `TestRedisRevocationWinsFill` |
