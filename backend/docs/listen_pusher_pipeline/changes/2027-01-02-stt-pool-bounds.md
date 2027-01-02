# STT clients are bounded and audio merges leave the sync pool

- Audio-merge artifact builds (`build_playback_artifact`, `ensure_conversation_artifact`) run on
  `postprocess_executor` instead of `sync_executor`. They wait on `storage_executor` children, so a burst of
  merges no longer takes the threads that uploads and transcription need.
- `get_stt_client()` bounds every phase: connect 5 s, read 60 s, write 30 s, pool 5 s (was 300 s except connect).
  Callers that pass their own timeout are unaffected.
- Async speaker embedding and hosted VAD take `get_stt_semaphore()` around the POST, as live transcription already
  did. All STT callers on one event loop therefore share its eight permits.
- Sync speaker embedding reuses one process-wide client, `get_stt_sync_client()`, with at most four connections,
  instead of opening a connection per clip. The default timeout is 60 s (was 300 s); a caller's own deadline is
  still forwarded and also covers the wait for a free connection.

No flag: the change activates on deploy. Pool rules: `backend/docs/async-executors.md`.
