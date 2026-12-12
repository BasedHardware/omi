# authsessionstore

Implements `authsession.Store` over Redis and `authsession.IDs` over the operating system's
random source. Design: [`docs/ports/authsession/DESIGN.md`](../../../docs/ports/authsession/DESIGN.md).

Keys and values are Python's (`backend/database/redis_db.py:974-1006`,
`backend/routers/auth.py:397-407`, `202-213`): `auth_session:{id}` and `auth_code:{code}`, JSON
with the same field names, so either runtime can finish a flow the other began.

A record is written by one `SET ... EX` (`redisx.SetEX`) and removed by one `GETDEL`
(`redisx.GetDel`). There is no read that leaves a record in place and no write without a
lifetime. A record that is taken is re-checked with the rules `authorize` applies; one that
fails is `ErrCorrupt`, and it is gone all the same.

This package's tests also hold the unit's handler tests, on a real Redis: a unit's own tests
may not import an adapter.

| Rule | Test |
| --- | --- |
| A session is Python's nine fields under Python's key, with a lifetime of at most 300 s | `TestSessionIsWrittenInPythonsShapeWithItsLifetime` |
| A session is taken exactly once | `TestSessionIsTakenExactlyOnce` |
| A grant is Python's eight fields, credentials as a JSON string, and is redeemed exactly once | `TestGrantIsWrittenInPythonsShapeAndRedeemedExactlyOnce` |
| The bytes Python's `json.dumps` writes are readable | `TestRecordsPythonWroteAreReadable` |
| A record with an unknown provider, a redirect outside the allow-list, no challenge or a method other than S256 is refused and still removed | `TestCorruptRecordIsRefusedAndStillRemoved` |
| A grant without bound credentials is not a grant | `TestGrantWithoutBoundCredentialsIsNotAGrant` |
| A record cannot be written without a lifetime | `TestRecordCannotBeWrittenWithoutALifetime` |
| Redis owns expiry: a record in its last second is taken, an expired one is absent | `TestExpiredRecordIsAbsentAndOneNotYetExpiredIsTaken` |
| A Redis failure is `ErrUnavailable` on every call, never "absent" | `TestRedisDownIsUnavailableOnEveryCall`, `TestStoreWithoutRedisIsUnavailable` |
| An ended call does no Redis work and takes nothing | `TestEndedCallDoesNoRedisWork` |
| A store needs a redirect allow-list | `TestStoreNeedsAnAllowList` |
| Ids are distinct UUIDv4 | `TestIDsAreDistinctUUIDv4` |
| The unit's handler rules (listed in `internal/api/authsession/README.md`) | `TestSignInRunsAuthorizeCallbackTokenAndEachValueWorksOnce`, `TestOneCodeRedeemsOnceUnderConcurrency`, `TestOneStateIsTakenOnceUnderConcurrency`, `TestAuthorizeRefusals`, `TestAuthorizeAnswers`, `TestCallbackRefusals`, `TestAppleCallbackCarriesTheFirstAuthorizationName`, `TestTokenRefusals`, `TestStoreDownFailsClosedOnEveryRoute`, `TestLocalDevRouteDoesNotExistWithoutTheEmulator` |

Run: `./scripts/with-redis.sh go test -race -count=1 ./internal/adapters/authsessionstore/`.
Without a Redis server the tests skip; `TEST_REDIS_REQUIRED=1` (which the script sets) makes
that a failure.
