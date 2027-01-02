# Late transcript intake

New late recordings add a bounded late_audio_reason to the existing omi_sync_intake creation log.
Session sync off takes precedence over custom transcription. For managed sessions with sync enabled,
listen_wal_custody means Listen/WAL owns audio handling. The assignment has no receipt proving that
sound was stored, lost or attached elsewhere. Missing session signals can produce unknown.
Merges and retries keep the original log. No new labels, metrics, flags or storage operations.
See tests/unit/test_late_audio_reply.py for create and retry coverage.
