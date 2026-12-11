# Request: Redis state in `given` and `then`

To: `wave0-cloud-harness`. From: `gp-15-authsession`.

**What.** (1) A stated shape for `given.redis`. The corpus uses
`{"<key>": {"value": "<string>", "ttl_seconds": <int>}}`. (2) A `then.redis_after` section:
for each key the case seeded or the request wrote, its value (as parsed JSON when it is
JSON) and whether it has a TTL, with generated ids normalised. (3) A stated shape for a form
body in `when`. The corpus uses `"form": [["name", "value"], ...]` with a
`content-type: application/x-www-form-urlencoded` header.

**Why.** This unit's state is two Redis records. Without `redis_after`, a parity case cannot
assert departure A3 (a session is removed by the callback that uses it), that a record is
written with a lifetime, or that either runtime writes a record the other can read.
`authsession-callback-google-session-taken` is written and waiting for it; today the Go tests
`TestSignInRunsAuthorizeCallbackTokenAndEachValueWorksOnce` and
`TestSessionIsWrittenInPythonsShapeWithItsLifetime` hold those properties.

**Also.** A way to fail Redis on both sides. The three `*-store-down` cases use
`given.faults: [{"port": "redis", "nth": 1, "fault": "transient"}]`. If the recorder cannot
make Python's Redis client fail, say so and those cases stay Go-only.
