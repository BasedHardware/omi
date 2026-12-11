# Python oracle

Source: `a09850cd62db753029556299a53e7c46a9582b2a`. See the [route inventory](DESIGN.md) for handler and storage locations.

The initial corpus uses synthetic accounts and a fixed UTC clock. Each case has an unrecorded `then`. After registration, run `make parity-record UNIT=workstreams` and `make parity-rerecord UNIT=workstreams` before comparing against Go. The recorder owns response, Firestore effects and operation counts.

| Cases | Contract |
| --- | --- |
| Focus session create | Persistence shape, generated ID, UTC timestamp and nullable fields. `backend/database/focus_sessions.py:40-53` |
| Focus stats default day | Default to the fixed UTC day, with zero counts and an empty distractions array for an empty account. `backend/database/focus_sessions.py:172-214` |
| Focus session delete missing | Return 404. `backend/routers/focus_sessions.py:83-91` |
| Attention seen empty selection | Return 204. `backend/routers/pending_work.py:191-198` |
| Attention dismiss missing | Return 404. `backend/routers/pending_work.py:219-225` |
| Pending work empty account | Preserve projection fields and the configured Home projection value. `backend/routers/pending_work.py:37-55` |

Add populated and replay cases alongside implementation. Exercise concurrency against the emulator.

`workstreams-detail-missing` covers the missing parent guard at `backend/database/workstreams.py:585-594` and the 404 mapping at `backend/routers/workstreams.py:43-47`.
