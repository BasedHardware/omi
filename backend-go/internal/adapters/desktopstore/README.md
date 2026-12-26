# Desktop readiness

A request-scoped Redis `PING` drives `GET /ready`. The adapter uses the process-owned
`redisx.Client`, checks the apix call before I/O and returns a closed probe result.

- `TestRedisReadinessWireFailures` checks PING, unexpected replies, and error classification.
- `TestPublicRoutesWithRedisAndFirestoreFences` mounts all seven routes with a real Redis
  client, a Firestore-backed deletion gate. A tenant control returns
  403 for the same credential the public routes ignore.
- `TestReadySanitizesRedisAuthenticationFailure` checks the 503 reply against password-protected Redis.
