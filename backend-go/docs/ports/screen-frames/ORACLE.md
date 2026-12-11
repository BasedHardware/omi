# Screen frames oracle

Python source is pinned in [DESIGN.md](DESIGN.md). Corpus inputs use synthetic values and await Python recording. Only the parity recorder may populate `then` and the manifest.

| Cases | Source |
| --- | --- |
| Empty sync, UTC day list, empty summary | `backend/routers/desktop_screen_crisp.py:115–122`, `backend/routers/focus_sessions.py:128–171`, `backend/database/screen_activity.py:242–301` |
| Missing status, metadata-only pending | `backend/routers/frame_requests.py:236–277` |
| Default screenshot setting, missing public set | `backend/routers/screen_frames.py:166–190,404–441`, `backend/database/users.py:311–318` |

The API and adapter tests exercise cases that need multipart bytes, object mutations, signed URLs or concurrent writes. See [integration](requests/integration.md) for parity registration and remaining source differences.
