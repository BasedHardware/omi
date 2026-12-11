# pilot: the parity harness's fixture unit

DESIGN: the pilot is not a port. It is the smallest Go draft of two Python routes that the
parity runner can drive, kept to prove the harness: a faithful draft scores 1.00 on
`make parity UNIT=pilot`, and a broken one scores less. The memories port owns
`internal/api/pilot`, `internal/adapters/pilotstore` and `cmd/parityd/unit_pilot.go` from here
on and deletes them when its unit lands. The harness itself is described in
[`docs/port-lane.md`](../../port-lane.md) and [`parity/README.md`](../../../parity/README.md).

## D4 allowlist audit

Keep both routes disabled. At `origin/main` a4d6bca7aa the GET can register
client activity before reading memories. The POST can also persist memories.
The fixture has no production mount. It covers historical offset reads and
selected validation errors, including missing and non-string content. It
does not implement the complete Python model, archive and budget behavior,
or successful creates. The recorder and HTTP glue live on integration.

## What it reproduces

`GET /v3/memories` and `POST /v3/memories` (`backend/routers/memories.py`) behind the auth
chain in `backend/utils/other/endpoints.py`, in the recorder's environment
(`backend/testing/port_goldens/app.py`: Firestore emulator, no cursor secret,
`MEMORY_ENABLED=on`):

| Behaviour | Python | Go |
| --- | --- | --- |
| 401 for a missing or malformed bearer | `get_current_user_uid` | `principal` in `cmd/parityd/unit_pilot.go` |
| 403 while a deletion marker blocks the account | `enforce_account_deletion_gate` | `pilot.Gate`, `pilotstore.Marker` |
| platform and client-device registration, throttled in Redis | `record_user_platform`, `register_client_device` | `pilot.Device`, `pilotstore.Register` |
| list over historical rows: limit, offset, device scope, cursor refusals | `get_memories` offset path | `pilot.DecodeList`, `pilotstore.List`, `pilot.ListReply` |
| create body validation (422) | FastAPI model validation | `pilot.DecodeCreate` |

Left out, because a fixture cannot reproduce it exactly: a create that persists (an
eleven-document canonical ledger transaction in seven collections), a user seen for the first
time (Python also writes a privacy token document), cursor pagination (needs
`MEMORY_V3_CURSOR_SECRET`), canonical memory rows. A request that reaches one of these
answers 501, which no recorded case expects.

## Implicit state

- **The clock.** Python reads `datetime.now` for `last_active_at`, `first_seen_at` and
  `last_seen_at`; the recorder freezes it at `given.clock` and the kit hands the unit
  `clock.Fixed` at the same instant.
- **Redis throttle keys.** `users:{uid}:platform_write:{coarse}` and
  `users:{uid}:client_device_write:{id}` (`SET NX EX 600`) decide whether a request writes at
  all. A case seeds them in `given.redis`; the kit flushes Redis on every reset.
- **The deletion marker** at `account_deletions/{uid}`: its existence and raw `wipe_status`
  decide the gate, and `docstore.Fenced` reads it again inside the write transaction.
- **Environment.** No cursor secret is set, so Python can verify no cursor and every cursor
  is refused; `MEMORY_ENABLED=on`, or create answers 503 before validation.
- **Order in the auth chain.** Registration is written before the route validates anything,
  so a refused request (422, 400) has still recorded the device. The case
  `pilot-create-registers-client-device-before-validation` pins it.

## Crash and race table

| Point | What is durable | On redelivery |
| --- | --- | --- |
| Before the gate read | nothing | the request runs again from the start |
| After the Redis throttle key is taken, before the Firestore commit | the throttle key only | the registration write is skipped for ten minutes; Python has the same window (the key is taken before the write there too) |
| During the registration transaction | nothing or both documents: one fenced transaction | a repeat merges the same fields |
| Deletion begins after the gate read | the marker | `docstore.Fenced` refuses the write and the unit answers the gate's 403 |
| After the registration commit, before the response | both documents | the list is read again; a list writes nothing |
| Two requests for one user at once | one takes each throttle key | the other writes nothing for that key |

## Departures

None. Every recorded case passes with no `normalize` rule and no `expect_go`.
