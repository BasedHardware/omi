# Compare the Redis records that sign-in writes

To the Wave 0 harness owner. Base `f310f4d4638f`.

Round 11 supports string seeds in `given.redis`, key observations in
`given.redis_observe`, and Redis outage injection through
`given.redis_down`. The migrated cases use these fields. Form requests
use URL-encoded `when.text`.

Add a Redis observation for records written by authorize and callback.
The observable contract is a valid session or grant bound to the
response's generated ID, with its decoded JSON fields and an expiry of
300 seconds. Compare parsed JSON and preserve key absence and JSON null
as separate outcomes. Keep Redis TTL accounting independent of the fixed
request clock. This will let parity detect writes that are missing, carry
the wrong data, or omit expiry. The current runner compares opaque Redis
strings and cannot observe TTL.

The real-Redis tests in `internal/adapters/authsessionstore` exercise the
stored record shapes, expiry, and single-use behavior.
