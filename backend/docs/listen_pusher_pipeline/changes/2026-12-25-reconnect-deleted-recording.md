# A reconnect does not go back to a deleted recording

Deleting a conversation writes `users/{uid}/deleted_conversations/{id}` first and flags the row later. All three ways
back into a recording on [live listen](../live-listen.md) now read the marker:

- the client's own recording: in the transaction that binds the session (`database/recording_sessions.py`);
- its later continuation: in the transaction that resolves the pointer (`database/listen_continuations.py`);
- a socket without its own id: after the in-progress lookup (`utils/conversations/live_continuation.py`).

A marked recording counts as deleted: the binding does not change its row or renew its session's lease. For a later part, and for a
socket without its own id, the speech starts a new conversation and later reconnects stay in that one. A client that
names a deleted recording itself is still refused at admission (1008, `routers/listen/runtime.py`); the check in the
binding transaction closes the moment between admission and binding.

For a socket without its own id, an unreadable marker also starts a new conversation (`omi_fallback_total`,
`recording_continuation` to `new_generation`). End answers the retryable 503 instead. The two transactions fail as they
do for any other failed read. The cost is one to three document reads per reconnect.
