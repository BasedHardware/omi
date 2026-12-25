# A reconnect does not go back to a deleted recording

Deleting a conversation writes `users/{uid}/deleted_conversations/{id}` first and can stop before the row says
`deleted`. A socket that reconnected in that gap put new speech into the deleted recording, and it disappeared with it.
All three ways back into a recording on [live listen](../live-listen.md) now read the marker:

- the client's own recording: in the transaction that binds the session (`database/recording_sessions.py`);
- its later continuation: in the transaction that resolves the pointer (`database/listen_continuations.py`);
- a socket without its own id: after the in-progress lookup (`utils/conversations/live_continuation.py`).

A marked recording counts as deleted, so the speech starts a new conversation and later reconnects stay in that one.
The delete still owns the old row. For a socket without its own id, an unreadable marker also starts a new conversation
(`omi_fallback_total`, `recording_continuation` to `new_generation`); End reports the error instead. The two
transactions fail as they do for any other failed read. The cost is one document read per reconnect.
