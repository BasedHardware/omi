## Listen shutdown fallback pacing

The Python transcript writer used to sleep 50 ms before each fallback attempt during shutdown. Even when storage was healthy, that delay could leave queued speech unsaved at the close deadline.

The writer now pauses before each group of up to 16 successful fallback writes. It yields to the event loop between writes and still checks ordinary speech and photos every turn. Failure or a turn with no eligible fallback restores the pause. The existing retry clocks, queue limits and supervisor deadline apply. A deletion block stops the writer.

The synthetic deadline and lost-reply cases are in `backend/tests/unit/test_listen_fallback_shutdown.py`. This scheduling change adds no flag or storage. An outage that outlasts shutdown can still leave unsaved speech.
