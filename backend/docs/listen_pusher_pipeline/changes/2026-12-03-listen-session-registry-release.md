# Listen sessions leave the process registry on every exit

**What changed.** `ListenSessionRuntime.run()` now unregisters the session from `routers.listen.registry` in its
`finally`. Before this, only `_teardown()` unregistered. A session that registered and then ended before its
teardown stayed registered for the life of the process. Two examples: `conversations.prepare()` refusing a phone
whose previous socket is still draining (`WebSocketException` 1013 from `_claim_batch_producer`), and a codec
initialization failure. Each of those sessions kept its receiver, archive and 60 s audio ring buffer.

**Why.** With `LISTEN_BATCH_RECONNECT_ENABLED=true` on prod Listen (SCA-4019, first deployed to Listen on 2026-12-02),
about half of all sessions took the refusal path. Each pod grew 200–290 MiB/h and was evicted from its node.
Evidence: omi-workspace `data/run-2026-12-01-release-delay-audit/listen-evictions-2026-12-03.md`.

**Contract.** No wire, env or ordering change. The registry is the proactive-message delivery map described in
`../../listen_pusher_pipeline.mdx`. It now holds only sessions that are still running.

**Rollout.** Ships on with no flag. Rollback: revert the commit (the leak returns).

**Test.** `tests/unit/test_listen_registry_release.py`.
