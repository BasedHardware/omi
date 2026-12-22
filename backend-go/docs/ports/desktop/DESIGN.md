# Desktop public routes

The D4 allowlist covers only the seven method and path pairs below. The Python
references are `backend/routers/desktop_core.py` and `desktop_agent_vm.py`
at main commit `a4d6bca7aa`. All seven ignore credentials and request bodies.
No route requires a tenant, deletion check or rate counter.

## Reads

| Method | Exact path | Result |
| --- | --- | --- |
| GET | `/` | 200 health and release provenance |
| GET | `/health` | Same as the root |
| GET | `/ready` | 200 on Redis PONG, otherwise 503 |
| GET | `/.well-known/apple-developer-domain-association.txt` | 200 with zero bytes of UTF-8 plain text |
| GET | `/v2/agent/status` | 200 with JSON `null` so released clients stop polling |

## Writes

None. Both POST routes are permanent, side-effect-free tombstones.
`POST /v2/agent/provision` and `POST /v2/agent/vm/stop-self` always return
410 with the retirement detail. A 401 on provision would sign out older clients.

## Implicit state

Go snapshots release settings at startup and identifies itself with
`runtime_implementation="go"` per desktop-proxy decision D-5. Python reads
the environment per request and reports `"python"`. An explicitly empty
desktop SHA overrides the shared SHA. An absent desktop SHA falls back to
a nonempty shared SHA or JSON null. Provider credentials block startup.

An unset or empty REDIS_DB_HOST corresponds to a nil probe. Only readiness
performs I/O, using the process-owned Redis client. Public failures expose
only the readiness status and failure class, never the server diagnostic.

## Crash and race table

| Interruption or race | Durable effect | Recovery |
| --- | --- | --- |
| Process exits before sending a fixed response | None | Retry the same request |
| Connection fails during PING | None | Report unavailable with transport failure and probe again on the next request |
| Concurrent readiness checks | None | Each request observes its own PING result |
| Tenant deletion overlaps any request | None | Public outcomes are independent of tenant state |
