# Keep the first words when Soniox is full

With the key in the connection header, Soniox counts a live connection about one second after it opens
([their guide](https://docs.soniox.com/guides/authentication/migrate-websocket-authentication)). Over the limit it then
sends a 429 and closes. By that time it has accepted about a second of speech. The session already moved to the next
provider, but without the replay ring that speech never reached it and was missing from live text.

The paced live tail (`ReplayTailSocket`) now keeps what it writes in the first three seconds of a Soniox connection,
idle reopens included. If a 429 ends the connection before any text came out of it, the next provider gets that audio
first, at its original capture time. If text had already come out, nothing is sent again, so words cannot repeat.
No connection waits longer. A late 429 was already a temporary limit: the reason stays `provider_rate_limited`, the
Soniox circuit stays closed and there is no account bench.

Not covered:

- a recording that ends inside that first second: teardown never opens another provider;
- sessions with `STT_FAILOVER_RECOVERY_ENABLED=false`, which have no paced tail;
- multi-channel sessions, which do not change provider.

See `tests/unit/test_soniox_late_rate_limit.py`.
