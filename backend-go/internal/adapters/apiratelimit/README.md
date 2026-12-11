# apiratelimit

The HTTP shell's rate limiter over Redis. It implements `apix.Limiter` with the counters the
Python backend keeps: the same key (`rl:{policy}:{subject}`), the same script, the same
window arithmetic, so Python and Go replicas serving one policy during a ramp spend one
budget. Design: [`docs/ports/apix/DESIGN.md`](../../../docs/ports/apix/DESIGN.md).

`New(client, Config)` takes a `*redisx.Client` and the operator's three knobs as values
(`Boost`, `BoostExempt`, `Shadow`); the binary reads them once. `Take(ctx, limit, key)` is one
`EVAL` round trip and returns the count, the window's remaining seconds and the effective
maximum. Whether that count allows the request is `apix/rules.Decide`; what an error means
for the request is the route's `RateLimit.Outage`. `Ready(ctx)` is the readiness probe.

A rate counter is never custody: nothing here is needed to delete an account, and a lost
counter only opens a fresh window.

It reads no environment, logs nothing and registers no metric (the shell counts refusals,
fail-open requests and shadow refusals).

## Rules and the tests that hold them

The tests run on a real Redis (`scripts/with-redis.sh`).

| Rule | Test |
| --- | --- |
| `Script` is Python's `_RATE_LIMIT_LUA`, byte for byte: the text the recorder read from the running module and the text in `backend/database/redis_db.py` | `TestScriptIsPythonsScript` |
| For every recorded sequence the count, the TTL, the decision and the 429's numbers are Python's, under Python's key: the request that reaches the maximum is the last allowed, refused requests keep counting and do not extend the window, a new window opens when the first expires, and a counter that lost its expiry gets a fresh window | `TestTakeMatchesPythonForEveryRecordedSequence` |
| The boost multiplies the maximum, never below one, and never for an exempt policy; `New` refuses a zero, negative or non-finite boost (zero is an unset field, not Python's "one per window") and a nil client | `TestBoostAndExemptionMatchPython` |
| `DefaultBoostExempt` is Python's default exempt list, name for name; each call returns its own slice | `TestDefaultBoostExemptIsPythonsDefault` |
| Shadow mode is reported with the count, and the count is still kept | `TestShadowIsReportedAndStillCounts` |
| Two limiters on one Redis share a subject's counter; two subjects never share one | `TestTwoLimitersShareOneCounterPerSubject` |
| A key that does not hold a counter is an error, never a count | `TestTakeReturnsAnErrorForAKeyThatIsNotACounter` |
| An unreachable Redis is an error and not ready | `TestTakeAndReadyReturnAnErrorWhenRedisIsDown`, `TestReadyAnswersOnALiveRedis` |
