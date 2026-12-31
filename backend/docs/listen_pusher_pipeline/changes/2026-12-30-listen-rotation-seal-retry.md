# Stop polling retired Listen rotations on terminal or drained-empty dispositions

See [2. Conversation Lifecycle (Silence Timeout Path)](../conversation-lifecycle.md#2-conversation-lifecycle-silence-timeout-path).

When `LiveConversationController._seal_rotated` runs `process_conversation` on a retired
rotation with a reconnect producer token (`owned_timeout`), `process_conversation` previously
returned `False` for every non-finalized outcome, causing `_seal_rotated` to keep retrying
every 120 seconds while the socket remained connected.

- Terminal refusals (`missing`, `deleted`, `discarded`, `is_locked`, `deferred`, foreign
  `listen_batch_producer.token`, and terminal `request_finalization` statuses) now mark a
  `terminal` disposition and stop retrying immediately, releasing `_unsealed_rotations` and
  `_batch_producer_tokens`.
- Drained empty `server_batch_owned` rotations without `server_batch_audio_received` while
  `host.state.active` is `True` move from `_unsealed_rotations` to `_teardown_empty_rotations`,
  avoiding periodic Firestore polls while connected; `drain_rotations` merges them back on
  disconnect teardown (`active=False`) for one final delete-or-finalize pass.
- Rows with `server_batch_audio_received=True` without committed bounds and transient errors
  keep the existing retry and backoff behavior. No new feature flag or schema change.
  See `backend/tests/unit/test_listen_batch_speech_quiet.py`.
