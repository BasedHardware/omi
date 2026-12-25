# Send the Soniox key when the live connection opens

From 15 January 2027 Soniox refuses a live connection that does not send its key with the connection
([their rule](https://docs.soniox.com/guides/authentication/migrate-websocket-authentication)). The key used to go
in the start message. `connect_soniox` in `utils/stt/soniox.py` now puts it in the `Authorization: Bearer` header
and is the only place a live Soniox connection is built, idle reopens included. The start message no longer
carries a key, so a broken header fails in the canary instead of on the deadline.

`websockets` prints handshake headers at DEBUG. These connections use a logger pinned to INFO, so the key stays out
of logs at any log level.

A wrong or missing key is answered by a 401 frame just after the connection opens (30–160 ms on 2026-12-25). The
serving check that follows every new dial waits 300 ms, so a session refused at the start moves to the next provider
before Soniox gets any audio. A reopen after a pause has no such check: if the key is refused mid-session, a session
without the replay ring loses the first 0.1 s or so of that phrase from live text before it moves on.

There is no flag. Before 15 January, roll back by redeploying the previous image; after it, that image cannot use
Soniox live.
See `tests/unit/test_soniox_connection_auth.py`.
