# DB waits before task claims

SCA-9169 recurred on a revision with the two-second Redis socket timeout. A request waiting for a DB worker has no socket yet. The enrichment age and demotion checks share ten seconds including queue time. The quarantine job read also has ten seconds. Provider STT resolves the outbox on that same pool before claiming a row, since its later privacy check requires a DB worker. Expiry returns the existing 409 dependency retry. The budget ends before a paid attempt, and does not cancel a vendor call or its settlement.

On expiry, look for `event=db_preflight_expired` with grouped DB worker source locations, sampled at most once per minute. A running synchronous operation can still finish after its caller leaves. The test in `tests/unit/test_db_preflight.py` covers a stalled pool and recovery. Release owns rollout. Revert the change to remove the guard.
