# websockets 17.4: every dial stays on the legacy client

The locks move `websockets` from 12.0 to 17.4. Since 14.0 the top-level `websockets.connect` is another client: it
refuses `extra_headers`, raises `InvalidStatus` instead of `InvalidStatusCode`, has no `.open`, `.closed` or
`response_headers`, and uses proxies from the environment.

- Pusher, the custody mirror, the Omni relay, Soniox, Modulate (default and routed) and Parakeet dial with
  `websockets.legacy.client`, the client 12.0 gave them. Uvicorn serves with the legacy server on both versions.
- `scripts/pusher_semantic_probe.py` does the same, because two deploy workflows install 12.0 for it.
- Tests that open a real socket use the legacy client and server too, so they exercise what production runs.
- 17.4 dropped the lock 12.0 held while a legacy connection waits for a slow peer, but still allows one waiter: a
  second writer or the automatic pong then breaks the connection. `utils/websocket_write_lock.py` puts one lock per
  connection back, for dials and Uvicorn. Backend, desktop backend, Pusher, the batch worker and Parakeet install it at
  start. Parakeet now pins `websockets==17.4` and starts Uvicorn with `--ws websockets`: its Uvicorn is not pinned,
  and 0.58 picks another server by default.
- The Deepgram SDK picks its own synchronous client. On 17.4 that client also sends a keepalive ping every 20 s and
  follows proxy variables.

`tests/unit/test_websocket_transport.py` opens every dial on loopback and fails when served code imports the
top-level client. No flag or environment variable changes.
